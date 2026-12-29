"""I18N-SRV-1: the server refusal messages the interface translates stay in step with the server.

frontend/src/i18n/serverMessages.ts lists exact server messages (the translation keys). The API client passes every
error message through the active language, so a listed message is shown translated. If a listed message changes on the
server, its translation would silently stop matching: this test fails instead.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from app.services import demo_policy
from app.services.auth import RateLimitedError
from app.services.facebook.connections import FacebookDisabledError
from app.services.instagram.connections import IntegrationDisabledError
from app.services.instagram.jobs import SyncUnavailableError
from app.services.messaging import send

BACKEND = Path(__file__).resolve().parents[1]
LIST = BACKEND.parent / "frontend" / "src" / "i18n" / "serverMessages.ts"

FIXED_REFUSALS = [
    demo_policy.READ_ONLY_MESSAGE,
    demo_policy.MESSAGE,
    demo_policy.WRITE_MESSAGE,
    demo_policy.ProviderWriteUnscoped("x").message,
    send.DISABLED_MESSAGE,
    RateLimitedError("x").message,
    FacebookDisabledError("x").message,
    IntegrationDisabledError("x").message,
    SyncUnavailableError().message,
]


def _listed() -> list[str]:
    text = LIST.read_text(encoding="utf-8")
    raw = re.findall(r"msg\('((?:[^'\\]|\\.)*)'\)", text)
    return [re.sub(r"\\(.)", r"\1", item) for item in raw]


def _server_literals() -> set[str]:
    """Every literal message raised in app/ (first argument or message=) plus the module-level message constants."""
    found: set[str] = set(FIXED_REFUSALS)
    for path in (BACKEND / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                call = node.exc
                arg = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "message"), None)
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.add(arg.value)
    return found


def test_every_listed_message_is_a_current_server_message():
    listed = _listed()
    assert listed, "serverMessages.ts lists no messages"
    server = _server_literals()  # parse app/ once, not once per listed message
    stale = [m for m in listed if m not in server]
    assert stale == [], f"listed messages the server no longer sends (update serverMessages.ts and translations): {stale}"


def test_fixed_refusals_are_translated():
    listed = set(_listed())
    assert [m for m in FIXED_REFUSALS if m not in listed] == []


def test_list_has_no_duplicates():
    listed = _listed()
    assert len(listed) == len(set(listed))
