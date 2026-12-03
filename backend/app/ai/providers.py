"""Provider adapters. Each turns (system prompt, user content, JSON schema) into a dict + usage, nothing more.

* ``AnthropicProvider`` — Messages API (``POST {base}/v1/messages``) with a single forced tool whose
  ``input_schema`` is the output schema, so the model must answer with structured tool input.
* ``OpenAICompatibleProvider`` — ``POST {base}/chat/completions`` with ``response_format: json_schema``
  (OpenAI and the many providers/gateways that implement the same endpoint).
* ``ClaudeCLIProvider`` — the owner's Claude subscription through the Claude Code CLI (``claude -p`` with a JSON
  schema, no tools/MCP/settings/session), run locally or through the host bridge (``deploy/claude-bridge``). No API key.

No tools other than the output schema are ever offered, so model output cannot trigger actions. Adapters
map HTTP failures onto ``app.ai.errors``; they never log request bodies (which contain prompts) or keys.
"""

from __future__ import annotations

import json
import logging
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.core.config import DEFAULT_CLI_MODEL, Settings

from .errors import AIAuthError, AIDisabledError, AIError, AIInvalidOutputError, AIProviderUnavailableError, AIRateLimitedError, AIRequestError, AITimeoutError

logger = logging.getLogger("nadia.ai")
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

ANTHROPIC_DEFAULT_BASE = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2023-06-01"


@dataclass
class ProviderResult:
    data: dict[str, Any]
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int = 0
    raw_stop_reason: str | None = field(default=None, repr=False)
    calls: int = 1                      # provider invocations behind this result (an invalid-output retry makes 2)
    cost_usd: float | None = None       # claude_cli: list-price *equivalent* reported by the CLI, not real spend


class AIProvider(Protocol):
    name: str
    model: str

    def complete_structured(self, *, system: str, user: str, schema_name: str, schema: dict[str, Any], max_output_tokens: int) -> ProviderResult: ...

    def close(self) -> None: ...


def _retry_after(response: httpx.Response) -> float | None:
    for header in ("retry-after", "x-ratelimit-reset-requests"):
        value = response.headers.get(header)
        if value:
            try:
                return float(value.rstrip("s"))
            except ValueError:
                continue
    return None


def _map_http_error(response: httpx.Response) -> Exception:
    status = response.status_code
    if status == 429:
        return AIRateLimitedError(retry_after=_retry_after(response))
    if status in (401, 403):
        return AIAuthError()
    if status == 404:
        return AIAuthError("The configured AI model or endpoint was not found. An administrator must check AI_MODEL / AI_BASE_URL.")
    if status in (408, 409) or status >= 500:  # 529 = Anthropic overloaded
        return AIProviderUnavailableError(retry_after=_retry_after(response))
    return AIRequestError()


class _HttpProvider:
    name = "base"

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        if not settings.ai_enabled or settings.ai_model is None or settings.ai_api_key is None:
            raise AIDisabledError()
        self.model = settings.ai_model
        self._key = settings.ai_api_key.get_secret_value()
        self._http = httpx.Client(transport=transport, timeout=httpx.Timeout(settings.ai_timeout_seconds), follow_redirects=False)

    def close(self) -> None:
        self._http.close()

    def _post(self, url: str, *, headers: dict[str, str], body: dict) -> tuple[dict, int]:
        started = time.perf_counter()
        try:
            response = self._http.post(url, headers=headers, json=body)
        except httpx.TimeoutException:
            raise AITimeoutError() from None
        except httpx.HTTPError as exc:
            logger.warning("AI provider network error %s (%s)", exc.__class__.__name__, self.name)
            raise AIProviderUnavailableError() from None
        latency = int((time.perf_counter() - started) * 1000)
        if not response.is_success:
            logger.warning("AI provider error http=%s provider=%s model=%s", response.status_code, self.name, self.model)
            raise _map_http_error(response)
        try:
            payload = response.json()
        except ValueError:
            raise AIInvalidOutputError() from None
        if not isinstance(payload, dict):
            raise AIInvalidOutputError()
        return payload, latency


class AnthropicProvider(_HttpProvider):
    name = "anthropic"

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(settings, transport=transport)
        self._base = (settings.ai_base_url or ANTHROPIC_DEFAULT_BASE).rstrip("/")

    def complete_structured(self, *, system: str, user: str, schema_name: str, schema: dict[str, Any], max_output_tokens: int) -> ProviderResult:
        body = {
            "model": self.model,
            "max_tokens": max_output_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "tools": [{"name": schema_name, "description": "Return the result in this exact structure.", "input_schema": schema}],
            "tool_choice": {"type": "tool", "name": schema_name},
        }
        headers = {"x-api-key": self._key, "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
        payload, latency = self._post(f"{self._base}/v1/messages", headers=headers, body=body)
        blocks = payload.get("content") or []
        tool = next((b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == schema_name), None)
        if tool is None or not isinstance(tool.get("input"), dict):
            raise AIInvalidOutputError()
        usage = payload.get("usage") or {}
        return ProviderResult(data=tool["input"], model=str(payload.get("model") or self.model), input_tokens=usage.get("input_tokens"),
                              output_tokens=usage.get("output_tokens"), latency_ms=latency, raw_stop_reason=payload.get("stop_reason"))


class OpenAICompatibleProvider(_HttpProvider):
    name = "openai_compatible"

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(settings, transport=transport)
        assert settings.ai_base_url
        self._base = settings.ai_base_url.rstrip("/")

    def complete_structured(self, *, system: str, user: str, schema_name: str, schema: dict[str, Any], max_output_tokens: int) -> ProviderResult:
        body = {
            "model": self.model,
            "max_tokens": max_output_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": schema_name, "schema": schema, "strict": False}},
        }
        headers = {"authorization": f"Bearer {self._key}", "content-type": "application/json"}
        payload, latency = self._post(f"{self._base}/chat/completions", headers=headers, body=body)
        try:
            message = payload["choices"][0]["message"]
            content = message.get("content")
            data = json.loads(content) if isinstance(content, str) else content
        except (KeyError, IndexError, TypeError, ValueError):
            raise AIInvalidOutputError() from None
        if not isinstance(data, dict):
            raise AIInvalidOutputError()
        usage = payload.get("usage") or {}
        return ProviderResult(data=data, model=str(payload.get("model") or self.model), input_tokens=usage.get("prompt_tokens"),
                              output_tokens=usage.get("completion_tokens"), latency_ms=latency,
                              raw_stop_reason=(payload["choices"][0].get("finish_reason") if payload.get("choices") else None))


def _with_calls(exc: Exception, calls: int) -> Exception:
    exc.calls = calls  # type: ignore[attr-defined]
    return exc


class ClaudeCLIProvider:
    """``claude_cli``: one CLI invocation per attempt, at most ``AI_CLI_MAX_CONCURRENCY`` at once (``app.ai.limits``).

    The result is validated against the schema; invalid output is retried **once**, then ``AIInvalidOutputError``.
    Errors: not logged in → ``AIAuthError``; usage limit → ``AIRateLimitedError`` (with the reset time when the CLI
    says it); timeout → ``AITimeoutError``. Prompts are never logged — only duration, model and tokens.
    """

    name = "claude_cli"

    def __init__(self, settings: Settings, *, model: str | None = None, transport: httpx.BaseTransport | None = None,
                 env: dict[str, str] | None = None) -> None:
        from .claude_cli import find_claude_cli

        self.settings = settings
        self.model = model or settings.ai_model or DEFAULT_CLI_MODEL
        self._timeout = float(settings.ai_cli_timeout_seconds)
        self._bridge = settings.ai_cli_bridge_url.rstrip("/") if settings.ai_cli_bridge_url and settings.ai_cli_bridge_token else None
        self._token = settings.ai_cli_bridge_token.get_secret_value() if settings.ai_cli_bridge_token else None
        self._env = env
        self._http: httpx.Client | None = None
        self._cli: str | None = None
        if self._bridge:
            self._http = httpx.Client(transport=transport, timeout=httpx.Timeout(self._timeout + 30), follow_redirects=False)
        else:
            self._cli = find_claude_cli(settings.ai_cli_path, discover=settings.app_env != "test")
            if self._cli is None:
                raise AIDisabledError("AI_PROVIDER=claude_cli but the Claude Code CLI was not found (set AI_CLI_PATH or AI_CLI_BRIDGE_URL).")

    def close(self) -> None:
        if self._http is not None:
            self._http.close()

    # -------------------------------------------------------------------------------------------- one call
    def _run_local(self, system: str, user: str, schema: dict[str, Any]) -> tuple[int, str, str]:
        from .claude_cli import build_command, child_env

        assert self._cli
        command = build_command(self._cli, system=system, schema=schema, model=self.model)
        with tempfile.TemporaryDirectory(prefix="nadia-ai-") as cwd:
            try:
                done = subprocess.run(command, input=user, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                      timeout=self._timeout, cwd=cwd, env=child_env(self._env), shell=False)
            except subprocess.TimeoutExpired:
                raise AITimeoutError() from None
            except OSError as exc:
                logger.warning("claude_cli could not start (%s)", exc.__class__.__name__)
                raise AIProviderUnavailableError("The Claude Code CLI could not be started.") from None
        return done.returncode, done.stdout or "", done.stderr or ""

    def _run_bridge(self, system: str, user: str, schema: dict[str, Any]) -> tuple[int, str, str]:
        assert self._http and self._bridge
        try:
            response = self._http.post(f"{self._bridge}/v1/structured", headers={"authorization": f"Bearer {self._token}"},
                                       json={"system": system, "user": user, "schema": schema, "model": self.model})
        except httpx.TimeoutException:
            raise AITimeoutError() from None
        except httpx.HTTPError as exc:
            logger.warning("claude bridge network error %s", exc.__class__.__name__)
            raise AIProviderUnavailableError("The Claude bridge is not reachable.") from None
        if response.status_code in (401, 403):
            raise AIAuthError("The Claude bridge rejected NADIA's token. Check AI_CLI_BRIDGE_TOKEN on both sides.")
        if response.status_code == 429:
            raise AIProviderUnavailableError("The Claude bridge is busy (queue full).", retry_after=_retry_after(response))
        if response.status_code == 504:
            raise AITimeoutError()
        if not response.is_success:
            raise AIProviderUnavailableError()
        try:
            body = response.json()
        except ValueError:
            raise AIProviderUnavailableError() from None
        if not isinstance(body, dict):
            raise AIProviderUnavailableError()
        return int(body.get("exitCode") or 0), str(body.get("stdout") or ""), str(body.get("stderr") or "")

    def _once(self, system: str, user: str, schema: dict[str, Any]):
        from .claude_cli import classify_failure, parse_output, schema_errors

        code, stdout, stderr = (self._run_bridge if self._bridge else self._run_local)(system, user, schema)
        parsed = parse_output(stdout)
        failure_text = " ".join(filter(None, [parsed.text if parsed else stdout[-2000:], stderr[-2000:]]))
        if parsed is None or parsed.is_error or code != 0:
            kind, retry_after, hint = classify_failure(failure_text)
            if kind == "auth":
                raise AIAuthError("The Claude Code CLI is not logged in. Run `claude` once as this user and sign in with the subscription.")
            if kind == "rate_limited":
                msg = "The Claude subscription usage limit is reached." + (f" It resets {hint}." if hint else "")
                raise AIRateLimitedError(msg, retry_after=retry_after)
            if parsed is None or parsed.data is None:
                raise AIProviderUnavailableError("The Claude Code CLI failed.")
        if parsed.data is None or schema_errors(parsed.data, schema):
            return parsed, False
        return parsed, True

    def complete_structured(self, *, system: str, user: str, schema_name: str, schema: dict[str, Any], max_output_tokens: int) -> ProviderResult:
        from .limits import SlotBusy, cli_slot

        started = time.perf_counter()
        calls, tokens_in, tokens_out, cost = 0, 0, 0, 0.0
        try:
            with cli_slot(self.settings):
                for _attempt in range(2):
                    calls += 1
                    try:
                        parsed, ok = self._once(system, user, schema)
                    except AIError as exc:
                        raise _with_calls(exc, calls) from None
                    tokens_in += parsed.input_tokens or 0
                    tokens_out += parsed.output_tokens or 0
                    cost += parsed.cost_usd or 0.0
                    if ok:
                        latency = int((time.perf_counter() - started) * 1000)
                        model = parsed.model or self.model
                        logger.info("claude_cli ok model=%s in=%s out=%s ms=%s calls=%s", model, tokens_in, tokens_out, latency, calls)
                        return ProviderResult(data=parsed.data or {}, model=model, input_tokens=tokens_in or None, output_tokens=tokens_out or None,
                                              latency_ms=latency, calls=calls, cost_usd=round(cost, 6) if cost else None)
        except SlotBusy:
            raise _with_calls(AIProviderUnavailableError("Another AI call is still running; NADIA makes one at a time."), 0) from None
        logger.info("claude_cli invalid output model=%s ms=%s calls=%s", self.model, int((time.perf_counter() - started) * 1000), calls)
        raise _with_calls(AIInvalidOutputError(), calls)


def build_provider(settings: Settings, *, transport: httpx.BaseTransport | None = None, model: str | None = None) -> AIProvider:
    if settings.ai_provider == "claude_cli":
        return ClaudeCLIProvider(settings, model=model, transport=transport)
    if settings.ai_provider == "anthropic":
        return AnthropicProvider(settings, transport=transport)
    if settings.ai_provider == "openai_compatible":
        return OpenAICompatibleProvider(settings, transport=transport)
    raise AIDisabledError()
