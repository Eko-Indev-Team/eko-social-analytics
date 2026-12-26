"""Tools of the ``reporter`` agent (docs/AGENTS_PLAN.md #8).

* ``send_email_report`` — sends the rendered report (HTML + plain text) over the configured SMTP to internal recipients
  only: every address must be in an allowed email domain (``ALLOWED_EMAIL_DOMAINS``). Low risk (team-only), so it runs
  automatically at L2. Emails cannot be recalled, so there is no undo.
* ``update_tracker_sheet`` — appends or updates the report's row in the team's tracker Google Sheet through the **Google
  Sheets API with a service account** (``GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON`` = path to the key file; the sheet id from
  the agent settings or ``GOOGLE_SHEETS_SPREADSHEET_ID``). This is the only path — never browser automation. Always needs
  approval. Undo restores the previous row values or clears the appended row. ``not_configured`` without the settings.

No secrets are logged or returned: the service-account key is read from the file at run time and only an access token
(kept in memory for one call) leaves this module, to Google.
"""

from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import Settings

from .base import AgentContext
from .tools import Tool, ToolError, register

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
SHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,120}$")
MAX_RECIPIENTS = 25

# Tests install an ``httpx.MockTransport`` here (a fake Sheets API); production uses the network.
SHEETS_TRANSPORT: httpx.BaseTransport | None = None


# ============================================================================================ email
def allowed_recipients(settings: Settings, emails: list[str]) -> tuple[list[str], list[str]]:
    """(allowed, refused): syntactically valid addresses in an allowed email domain, de-duplicated, capped."""
    ok, refused = [], []
    for raw in emails:
        email = str(raw or "").strip().lower()
        if not email:
            continue
        if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[a-z]{2,}", email) or not settings.email_domain_allowed(email):
            refused.append(email)
        elif email not in ok:
            ok.append(email)
    return ok[:MAX_RECIPIENTS], refused


def opted_in(ctx: AgentContext, recipients: list[str]) -> tuple[list[str], list[str]]:
    """(send to, left out): reports go only to active members of this workspace who switched e-mail on in their own
    notification settings (and did not switch reports off), and only while NOTIFICATIONS_EMAIL_ENABLED and SMTP are on."""
    from app.core.tenancy import active_workspace, bind_workspace
    from app.services.notifications import opted_in_addresses

    bound = active_workspace(ctx.db)
    if bound is None:
        bind_workspace(ctx.db, ctx.workspace_id)
    elif bound != ctx.workspace_id:
        raise ToolError("This action belongs to another workspace.")
    return opted_in_addresses(ctx.db, ctx.settings, recipients, category="reports")


def _email_parts(ctx: AgentContext, payload: dict[str, Any]) -> tuple[str, str, str | None, list[str]]:
    import html as html_lib

    subject = str(payload.get("subject") or "").strip()[:250]
    text = str(payload.get("text") or "").strip()
    if not subject or not text:
        raise ToolError("The report needs a subject and a body.")
    recipients, refused = allowed_recipients(ctx.settings, list(payload.get("recipients") or []))
    if refused:
        raise ToolError("Reports go to internal team addresses only; not allowed: " + ", ".join(refused[:5]))
    if not recipients:
        raise ToolError("The report has no recipients.")
    html_body = payload.get("html") or None
    note = str(payload.get("note") or "").strip()
    if note:
        text = f"{note}\n\n{text}"
        if html_body:
            html_body = (f'<p style="font-family:Arial,sans-serif;font-size:14px;padding:8px 12px;background:#fff7e6;border-radius:6px">'
                         f"{html_lib.escape(note)}</p>{html_body}")
    return subject, text, html_body, recipients


def email_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    subject, _text, html_body, recipients = _email_parts(ctx, payload)
    allowed, left_out = opted_in(ctx, recipients)
    return {"subject": subject, "recipients": allowed, "notOptedIn": left_out, "html": bool(html_body),
            "smtpConfigured": ctx.settings.smtp_configured, "emailEnabled": ctx.settings.notification_email_available}


def email_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services import mailer

    if not ctx.settings.smtp_configured:
        raise ToolError("not_configured: SMTP is not configured (SMTP_HOST / SMTP_FROM).")
    if not ctx.settings.notification_email_available:
        raise ToolError("not_configured: e-mail is switched off (NOTIFICATIONS_EMAIL_ENABLED=false).")
    subject, text, html_body, recipients = _email_parts(ctx, payload)
    allowed, left_out = opted_in(ctx, recipients)
    if not allowed:
        raise ToolError("No recipient has switched on e-mail in their NADIA notification settings; nothing was sent.")
    sent, failed = [], []
    for to in allowed:
        (sent if mailer.send_email(ctx.settings, to=to, subject=subject, text=text, html_body=html_body) else failed).append(to)
    if not sent:
        raise ToolError("The report email could not be sent (SMTP refused or unreachable).")
    return {"sent": len(sent), "recipients": sent, "failed": failed, "notOptedIn": left_out, "subject": subject}


register(Tool(
    name="send_email_report", risk="low", permission="write", requires_approval=False,
    description=("Emails the report (HTML + plain text) over SMTP to team members in the allowed email domain who switched e-mail "
                 "on in their own notification settings (needs NOTIFICATIONS_EMAIL_ENABLED)."),
    run=email_run, dry_run=email_dry_run, undo=None, editable_fields=("subject", "note"),
))


# ===================================================================================== Google Sheets
def sheets_configured(settings: Settings, sheet_id: str | None) -> tuple[bool, str]:
    path = getattr(settings, "google_sheets_service_account_json", None)
    if not path:
        return False, "GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON is not set"
    if not Path(path).is_file():
        return False, "The Google Sheets service-account file was not found"
    if not sheet_id or not SHEET_ID_RE.fullmatch(sheet_id):
        return False, "No tracker sheet id is set (reporter settings → sheet id, or GOOGLE_SHEETS_SPREADSHEET_ID)"
    return True, "Google Sheets service account configured"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _service_account(settings: Settings) -> dict[str, Any]:
    path = getattr(settings, "google_sheets_service_account_json", None)
    try:
        info = json.loads(Path(str(path)).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raise ToolError("not_configured: the Google Sheets service-account file could not be read.") from None
    if info.get("type") != "service_account" or not info.get("client_email") or not info.get("private_key"):
        raise ToolError("not_configured: the Google Sheets file is not a service-account key.")
    return info


def _signed_assertion(info: dict[str, Any], now: int) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    header = {"alg": "RS256", "typ": "JWT"}
    if info.get("private_key_id"):
        header["kid"] = info["private_key_id"]
    claims = {"iss": info["client_email"], "scope": SHEETS_SCOPE, "aud": GOOGLE_TOKEN_URL, "iat": now, "exp": now + 3600}
    signing_input = f"{_b64(json.dumps(header, separators=(',', ':')).encode())}.{_b64(json.dumps(claims, separators=(',', ':')).encode())}"
    try:
        key = serialization.load_pem_private_key(info["private_key"].encode(), password=None)
        signature = key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())  # type: ignore[union-attr,call-arg]
    except (ValueError, TypeError):
        raise ToolError("not_configured: the service-account private key could not be loaded.") from None
    return f"{signing_input}.{_b64(signature)}"


class SheetsClient:
    """The few Sheets API v4 calls the tracker needs (values get / update / append / clear)."""

    def __init__(self, settings: Settings, spreadsheet_id: str) -> None:
        if not SHEET_ID_RE.fullmatch(spreadsheet_id or ""):
            raise ToolError("The tracker sheet id is not valid.")
        self.spreadsheet_id = spreadsheet_id
        self._http = httpx.Client(transport=SHEETS_TRANSPORT, timeout=httpx.Timeout(15.0), follow_redirects=False)
        info = _service_account(settings)
        response = self._call("POST", GOOGLE_TOKEN_URL, data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": _signed_assertion(info, int(time.time()))}, auth=False)
        token = response.get("access_token")
        if not token:
            raise ToolError("Google did not return an access token for the service account.")
        self._token = token

    def close(self) -> None:
        self._http.close()

    def _call(self, method: str, url: str, *, auth: bool = True, **kwargs) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token}"} if auth else {}
        try:
            response = self._http.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError:
            raise ToolError("Google Sheets could not be reached.") from None
        if response.status_code in (401, 403):
            raise ToolError("Google refused access: share the sheet with the service account's email (Editor) and check the key.")
        if response.status_code == 404:
            raise ToolError("The tracker sheet or tab was not found.")
        if response.status_code >= 400:
            raise ToolError(f"Google Sheets returned an error ({response.status_code}).")
        try:
            return response.json() if response.content else {}
        except ValueError:
            raise ToolError("Google Sheets returned an unexpected response.") from None

    def _url(self, a1: str, suffix: str = "") -> str:
        return f"{SHEETS_API}/{self.spreadsheet_id}/values/{quote(a1, safe='')}{suffix}"

    def get(self, a1: str) -> list[list[Any]]:
        return self._call("GET", self._url(a1)).get("values") or []

    def update(self, a1: str, values: list[list[Any]]) -> dict[str, Any]:
        return self._call("PUT", self._url(a1), params={"valueInputOption": "USER_ENTERED"}, json={"range": a1, "values": values})

    def append(self, a1: str, values: list[list[Any]]) -> dict[str, Any]:
        return self._call("POST", self._url(a1, ":append"), params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                          json={"values": values})

    def clear(self, a1: str) -> dict[str, Any]:
        return self._call("POST", self._url(a1, ":clear"), json={})


def tab_range(tab: str, cells: str) -> str:
    return "'" + tab.replace("'", "''") + "'!" + cells


def _sheet_fields(ctx: AgentContext, payload: dict[str, Any]) -> tuple[str, str, str, list[Any], list[Any]]:
    sheet_id = str(payload.get("spreadsheetId") or getattr(ctx.settings, "google_sheets_spreadsheet_id", None) or "").strip()
    ok, why = sheets_configured(ctx.settings, sheet_id)
    if not ok:
        raise ToolError(f"not_configured: {why}.")
    tab = str(payload.get("tab") or "NADIA tracker").strip()[:90] or "NADIA tracker"
    key = str(payload.get("key") or "").strip()
    row = list(payload.get("row") or [])
    header = list(payload.get("header") or [])
    if not key or not row or str(row[0]) != key:
        raise ToolError("The tracker row needs its key in the first column.")
    return sheet_id, tab, key, header, row


def sheet_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    sheet_id, tab, key, _header, row = _sheet_fields(ctx, payload)
    return {"spreadsheetId": sheet_id, "tab": tab, "key": key, "columns": len(row), "mode": "append or update"}


def _column(n: int) -> str:
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out or "A"


def sheet_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    sheet_id, tab, key, header, row = _sheet_fields(ctx, payload)
    client = SheetsClient(ctx.settings, sheet_id)
    try:
        keys = [r[0] if r else "" for r in client.get(tab_range(tab, "A:A"))]
        last = _column(max(len(row), len(header), 1))
        if key in keys:
            line = keys.index(key) + 1
            a1 = tab_range(tab, f"A{line}:{last}{line}")
            previous = client.get(a1)
            client.update(a1, [row])
            return {"mode": "updated", "range": a1, "undo": {"spreadsheetId": sheet_id, "range": a1, "previous": previous or [[""] * len(row)]}}
        values = [header, row] if not any(keys) and header else [row]
        result = client.append(tab_range(tab, "A1"), values)
        updated = (result.get("updates") or {}).get("updatedRange")
        return {"mode": "appended", "range": updated, "headerWritten": len(values) == 2,
                "undo": {"spreadsheetId": sheet_id, "clearRange": updated} if updated else None}
    finally:
        client.close()


def sheet_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    undo = undo or {}
    sheet_id = str(undo.get("spreadsheetId") or "")
    ok, why = sheets_configured(ctx.settings, sheet_id)
    if not ok:
        raise ToolError(f"not_configured: {why}.")
    client = SheetsClient(ctx.settings, sheet_id)
    try:
        if undo.get("range") and undo.get("previous") is not None:
            client.update(undo["range"], undo["previous"])
            return {"restored": undo["range"]}
        if undo.get("clearRange"):
            client.clear(undo["clearRange"])
            return {"cleared": undo["clearRange"]}
        raise ToolError("Nothing to undo.")
    finally:
        client.close()


register(Tool(
    name="update_tracker_sheet", risk="low", permission="write", requires_approval=True,
    description="Appends or updates the report's row in the team tracker Google Sheet (Sheets API, service account).",
    run=sheet_run, dry_run=sheet_dry_run, undo=sheet_undo, editable_fields=(),
))
