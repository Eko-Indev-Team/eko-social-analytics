"""Claude Code CLI plumbing for the ``claude_cli`` provider (stdlib only).

* ``find_claude_cli`` — ``AI_CLI_PATH``; else (Windows) the newest CLI bundled with the Claude desktop app under
  ``%LOCALAPPDATA%\\Claude-Data\\*\\claude-code\\<version>\\<hash>\\claude.exe``; else ``claude`` on PATH; else
  ``~/.local/bin/claude``. Discovery is off in tests, so a test can never reach the real CLI by accident.
* ``child_env`` — the minimal environment the CLI needs (PATH, home, app data, temp, locale, proxy). Every NADIA secret
  (database, Meta, Google, SMTP, Redis, keys…) and ``ANTHROPIC_*`` (which would switch the CLI to API billing) is left out.
* ``build_command`` — one non-interactive call: no tools, no MCP, no settings files, no slash commands, no session
  saved, structured output against a JSON schema. The user prompt goes on **stdin** (``-p`` with no positional prompt
  reads stdin), which avoids Windows command-line length and quoting limits.
* ``parse_output`` / ``classify_failure`` — the CLI's ``--output-format json`` result → data + usage, or an error kind.
* ``schema_errors`` — a small JSON-schema check (object/array/string/number/integer/boolean/null, enum, required,
  additionalProperties false, min/max length and items, minimum/maximum, ``$ref`` into ``$defs``, ``anyOf``).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Environment variables the CLI may need. Everything else is dropped.
ENV_ALLOW = {
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
    "LC_CTYPE", "USER", "USERNAME", "LOGNAME", "SHELL", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
    "XDG_RUNTIME_DIR", "CLAUDE_CONFIG_DIR", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTPS_PROXY", "HTTP_PROXY",
    "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
}
# Belt and braces: never pass these on, even if a future allow-list entry matched.
ENV_DENY_PREFIXES = ("DATABASE_", "SECRET", "INSTAGRAM_", "FACEBOOK_", "META_", "GOOGLE_", "SMTP_", "KIOSK_KAI", "AI_API_KEY", "REDIS",
                     "ANTHROPIC_", "AI_CLI_BRIDGE")
ENV_FIXED = {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1", "NO_COLOR": "1"}

_AUTH_RE = re.compile(r"not\s+logged\s+in|please\s+run\s+/?login|/login|invalid\s+api\s+key|authenticat|unauthori[sz]ed|oauth\s+token|"
                      r"credentials?\s+(?:are\s+)?(?:missing|invalid|expired)", re.I)
_LIMIT_RE = re.compile(r"usage\s+limit|limit\s+reached|rate[\s_-]?limit|limit\s+will\s+reset|out\s+of\s+(?:extra\s+)?usage|"
                       r"hit\s+your\s+(?:\S+\s+)?limit", re.I)
_RESET_EPOCH_RE = re.compile(r"\|\s*(\d{10})\b")
_RESET_TEXT_RE = re.compile(r"reset[s]?\s+(?:at\s+)?([^.\n|]{1,40})", re.I)


def _version_key(path: Path) -> tuple:
    """Newest first: the ``<version>`` folder parsed as numbers, then the file time."""
    version = path.parent.parent.name
    parts = tuple(int(p) for p in re.findall(r"\d+", version)) or (0,)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return parts, mtime


def _windows_bundled(local_appdata: str | None) -> str | None:
    if not local_appdata:
        return None
    base = Path(local_appdata) / "Claude-Data"
    if not base.is_dir():
        return None
    found = [p for p in base.glob("*/claude-code/*/*/claude.exe") if p.is_file()]
    if not found:
        return None
    return str(max(found, key=_version_key))


def discover_claude_cli(*, env: dict[str, str] | None = None, windows: bool | None = None) -> str | None:
    env = dict(os.environ) if env is None else env
    windows = (os.name == "nt") if windows is None else windows
    if windows:
        bundled = _windows_bundled(env.get("LOCALAPPDATA"))
        if bundled:
            return bundled
    on_path = shutil.which("claude", path=env.get("PATH"))
    if on_path:
        return on_path
    home = env.get("HOME") or env.get("USERPROFILE")
    if home:
        for name in ("claude.exe", "claude") if windows else ("claude",):
            candidate = Path(home) / ".local" / "bin" / name
            if candidate.is_file():
                return str(candidate)
    return None


_cache: dict[tuple, str | None] = {}


def find_claude_cli(explicit: str | None, *, discover: bool = True, env: dict[str, str] | None = None,
                    windows: bool | None = None) -> str | None:
    """The CLI to run, or None. ``explicit`` (AI_CLI_PATH) wins; it must exist. A cached discovery is re-done when the
    cached file disappeared (the desktop app's version folder changes on updates)."""
    if explicit:
        return explicit if Path(explicit).is_file() else None
    if not discover:
        return None
    env_now = dict(os.environ) if env is None else env
    key = (env_now.get("LOCALAPPDATA"), env_now.get("PATH"), env_now.get("HOME"), env_now.get("USERPROFILE"), windows)
    cached = _cache.get(key)
    if cached and Path(cached).is_file():
        return cached
    found = discover_claude_cli(env=env_now, windows=windows)
    _cache[key] = found
    return found


def child_env(source: dict[str, str] | None = None) -> dict[str, str]:
    source = dict(os.environ) if source is None else source
    out: dict[str, str] = {}
    for name, value in source.items():
        upper = name.upper()
        if upper not in ENV_ALLOW and name not in ENV_ALLOW:
            continue
        if any(upper.startswith(prefix) for prefix in ENV_DENY_PREFIXES):
            continue
        out[name] = value
    out.update(ENV_FIXED)
    return out


def build_command(cli: str, *, system: str, schema: dict[str, Any], model: str) -> list[str]:
    # A ``.py`` path (the tests' fake CLI) runs with this interpreter, so it works on Windows too.
    head = [sys.executable, cli] if cli.endswith(".py") else [cli]
    return [*head, "-p", "--system-prompt", system, "--json-schema", json.dumps(schema, separators=(",", ":"), ensure_ascii=True),
            "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
            "--model", model, "--output-format", "json"]


# ------------------------------------------------------------------------------------------------ output
@dataclass
class CliResult:
    data: dict[str, Any] | None
    model: str | None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    is_error: bool = False
    text: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def parse_output(stdout: str) -> CliResult | None:
    """The CLI's JSON result, or None when stdout is not one JSON object (the caller then classifies the text)."""
    text = (stdout or "").strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        # Some versions print log lines first: take the last line that is a JSON object.
        payload = None
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    payload = json.loads(line)
                    break
                except ValueError:
                    continue
        if payload is None:
            return None
    if isinstance(payload, list):  # stream-like array of messages: the final "result" message counts
        payload = next((m for m in reversed(payload) if isinstance(m, dict) and m.get("type") == "result"), None)
    if not isinstance(payload, dict):
        return None
    model_usage = payload.get("modelUsage") if isinstance(payload.get("modelUsage"), dict) else {}
    model = next(iter(model_usage), None)
    if model_usage:
        tokens_in = sum(_int(u.get("inputTokens")) + _int(u.get("cacheReadInputTokens")) + _int(u.get("cacheCreationInputTokens"))
                        for u in model_usage.values() if isinstance(u, dict))
        tokens_out = sum(_int(u.get("outputTokens")) for u in model_usage.values() if isinstance(u, dict))
    else:
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        tokens_in = _int(usage.get("input_tokens")) + _int(usage.get("cache_read_input_tokens")) + _int(usage.get("cache_creation_input_tokens"))
        tokens_out = _int(usage.get("output_tokens"))
    data = payload.get("structured_output")
    result_text = payload.get("result") if isinstance(payload.get("result"), str) else ""
    if not isinstance(data, dict) and result_text.strip().startswith("{"):
        try:
            candidate = json.loads(result_text)
            data = candidate if isinstance(candidate, dict) else None
        except ValueError:
            data = None
    cost = payload.get("total_cost_usd")
    return CliResult(data=data if isinstance(data, dict) else None, model=model, input_tokens=tokens_in or None, output_tokens=tokens_out or None,
                     cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
                     is_error=bool(payload.get("is_error")) or str(payload.get("subtype") or "").startswith("error"),
                     text=result_text, raw=payload)


def classify_failure(text: str, *, now: float | None = None) -> tuple[str, float | None, str | None]:
    """("auth" | "rate_limited" | "other", retry_after seconds, reset hint text)."""
    text = text or ""
    if _LIMIT_RE.search(text):
        retry_after, hint = None, None
        if m := _RESET_EPOCH_RE.search(text):
            retry_after = max(0.0, int(m.group(1)) - (now if now is not None else time.time()))
            hint = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(int(m.group(1))))
        elif m := _RESET_TEXT_RE.search(text):
            hint = m.group(1).strip()
        return "rate_limited", retry_after, hint
    if _AUTH_RE.search(text):
        return "auth", None, None
    return "other", None, None


# ------------------------------------------------------------------------------------------- schema check
def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        node: Any = root
        for part in ref[2:].split("/"):
            node = node.get(part, {}) if isinstance(node, dict) else {}
        return _resolve(node, root) if isinstance(node, dict) else {}
    return schema


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _type_ok(value: Any, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = _TYPES.get(kind)
    return True if expected is None else isinstance(value, expected)


def schema_errors(data: Any, schema: dict[str, Any], root: dict[str, Any] | None = None, path: str = "$") -> list[str]:
    root = root or schema
    schema = _resolve(schema, root)
    if "anyOf" in schema:
        options = schema["anyOf"]
        if not any(not schema_errors(data, opt, root, path) for opt in options):
            return [f"{path}: matches none of anyOf"]
        return []
    errors: list[str] = []
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else [kind] if kind else []
    if kinds and not any(_type_ok(data, k) for k in kinds):
        return [f"{path}: expected {kind}"]
    if "enum" in schema and data not in schema["enum"]:
        errors.append(f"{path}: not one of {schema['enum']}")
    if isinstance(data, str):
        if len(data) < int(schema.get("minLength", 0)):
            errors.append(f"{path}: too short")
        if "maxLength" in schema and len(data) > int(schema["maxLength"]):
            errors.append(f"{path}: too long")
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(f"{path}: below minimum")
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(f"{path}: above maximum")
    if isinstance(data, list):
        if len(data) < int(schema.get("minItems", 0)):
            errors.append(f"{path}: too few items")
        if "maxItems" in schema and len(data) > int(schema["maxItems"]):
            errors.append(f"{path}: too many items")
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(data):
                errors += schema_errors(item, schema["items"], root, f"{path}[{i}]")
    if isinstance(data, dict):
        props = schema.get("properties") or {}
        for name in schema.get("required") or []:
            if name not in data:
                errors.append(f"{path}.{name}: missing")
        if schema.get("additionalProperties") is False:
            errors += [f"{path}.{k}: not allowed" for k in data if k not in props]
        for name, sub in props.items():
            if name in data and isinstance(sub, dict):
                errors += schema_errors(data[name], sub, root, f"{path}.{name}")
    return errors
