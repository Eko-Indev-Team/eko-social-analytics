"""Outgoing email over SMTP (transactional messages only: password reset, workspace invitations).

* Configured with SMTP_HOST / SMTP_PORT / SMTP_USERNAME / SMTP_PASSWORD / SMTP_FROM / SMTP_STARTTLS.
  Port 465 uses implicit TLS; otherwise STARTTLS is used when SMTP_STARTTLS is true (the default).
* Without SMTP the message is not sent. In APP_ENV=development the password-reset link is logged at WARNING with a
  "DEV ONLY" prefix so local sign-in can be tested; in every other environment only "not configured" is logged.
* Message bodies (which contain single-use links) are never logged in production, and failures log only the error type.
* Attachments (report e-mails, P2-3) are checked before anything is sent: at most ``MAX_ATTACHMENTS`` files, a safe
  file name, an allowed type (CSV or XLSX) and a total size within ``REPORT_ATTACHMENT_MAX_BYTES``. A message that
  fails the check is not sent (:class:`AttachmentRejected`).
"""

from __future__ import annotations

import html
import logging
import re
import smtplib
import ssl
from collections.abc import Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr

from app.core.config import Settings

logger = logging.getLogger("nadia.mail")

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ATTACHMENT_TYPES = {"text/csv": ("text", "csv"), XLSX_TYPE: ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
SAFE_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
MAX_ATTACHMENTS = 4


@dataclass(frozen=True)
class Attachment:
    filename: str
    content_type: str
    data: bytes


class AttachmentRejected(ValueError):
    """The attachments break a limit; the message is not sent. Carries a reason code, never file content."""


def check_attachments(attachments: Sequence[Attachment], max_bytes: int) -> None:
    if len(attachments) > MAX_ATTACHMENTS:
        raise AttachmentRejected("too_many")
    for a in attachments:
        if not SAFE_FILENAME.fullmatch(a.filename) or ".." in a.filename:
            raise AttachmentRejected("unsafe_name")
        if a.content_type not in ATTACHMENT_TYPES:
            raise AttachmentRejected("type_not_allowed")
        if not a.data:
            raise AttachmentRejected("empty")
    if sum(len(a.data) for a in attachments) > max_bytes:
        raise AttachmentRejected("too_large")


def send_email(settings: Settings, *, to: str, subject: str, text: str, html_body: str | None = None, raise_errors: bool = False,
               attachments: Sequence[Attachment] | None = None) -> bool:
    """Sends one email. Returns False (and logs why, without the content) when it could not be sent. True means the
    SMTP server accepted the message, attachments included."""
    if not settings.smtp_configured:
        logger.warning("Email not sent: SMTP is not configured (set SMTP_HOST and SMTP_FROM).")
        return False
    if attachments:
        try:
            check_attachments(attachments, settings.report_attachment_max_bytes)
        except AttachmentRejected as exc:
            if raise_errors:
                raise
            logger.error("Email not sent: attachment rejected (%s).", exc)
            return False
    sender = settings.smtp_from or settings.smtp_username or ""
    message = EmailMessage()
    name, address = parseaddr(sender)
    message["From"] = formataddr((name, address)) if name else address
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=address.rpartition("@")[2] or None)
    message.set_content(text)
    if html_body:
        message.add_alternative(html_body, subtype="html")
    for a in attachments or ():
        maintype, subtype = ATTACHMENT_TYPES[a.content_type]
        message.add_attachment(a.data, maintype=maintype, subtype=subtype, filename=a.filename)
    context = ssl.create_default_context()
    try:
        if settings.smtp_port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds, context=context)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds)
        with server:
            if settings.smtp_use_starttls:
                server.starttls(context=context)
            if settings.smtp_username and settings.smtp_password:
                server.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            server.send_message(message)
        return True
    except (smtplib.SMTPException, OSError) as exc:
        if raise_errors:
            raise
        logger.error("Email could not be sent (%s).", exc.__class__.__name__)
        return False


def password_reset_message(link: str, ttl_minutes: int) -> tuple[str, str, str]:
    """(subject, plain text, html) for the reset email."""
    subject = "Reset your NADIA password"
    text = (
        "Someone (hopefully you) asked to reset the password for your NADIA account.\n\n"
        f"Open this link to choose a new password. It expires in {ttl_minutes} minutes and works once:\n\n{link}\n\n"
        "If you did not ask for this, you can ignore this email. Your password stays the same.\n"
    )
    safe = html.escape(link, quote=True)
    body = (
        '<!doctype html><html><body style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1f2937;line-height:1.5">'
        "<p>Someone (hopefully you) asked to reset the password for your NADIA account.</p>"
        f'<p><a href="{safe}" style="display:inline-block;padding:10px 18px;background:#0284c7;color:#ffffff;'
        'text-decoration:none;border-radius:6px;font-weight:bold">Choose a new password</a></p>'
        f"<p>This link expires in {ttl_minutes} minutes and works once. If the button does not work, copy this address:<br>"
        f'<span style="word-break:break-all">{safe}</span></p>'
        "<p>If you did not ask for this, you can ignore this email. Your password stays the same.</p>"
        "</body></html>"
    )
    return subject, text, body


def deliver_password_reset(settings: Settings, *, to: str, link: str) -> bool:
    """Background task: sends the reset email, or (development only) logs the link when SMTP is not configured."""
    if not settings.smtp_configured:
        if settings.app_env == "development":
            # The log redaction filter masks "token=<value>", so the token is printed on its own: open the page, then
            # append the value after "?token=" in the address bar.
            base, _, query = link.partition("?")
            token = query.split("token=", 1)[1] if "token=" in query else ""
            logger.warning("DEV ONLY - SMTP is not configured, so the password reset email was not sent. "
                           "Open %s?token= followed by this value: %s", base, token)
        else:
            logger.warning("Password reset email not sent: SMTP is not configured.")
        return False
    subject, text, body = password_reset_message(link, settings.password_reset_ttl_minutes)
    return send_email(settings, to=to, subject=subject, text=text, html_body=body)


def invitation_message(link: str, *, workspace_name: str, inviter_name: str, ttl_hours: int) -> tuple[str, str, str]:
    """(subject, plain text, html) for a workspace invitation (P2-4)."""
    subject = f"You are invited to {workspace_name} on NADIA"
    text = (
        f"{inviter_name} invited you to the {workspace_name} workspace on NADIA.\n\n"
        f"Open this link to accept. It expires in {ttl_hours} hours and works once:\n\n{link}\n\n"
        "If you did not expect this invitation, you can ignore this email.\n"
    )
    safe, ws, who = html.escape(link, quote=True), html.escape(workspace_name), html.escape(inviter_name)
    body = (
        '<!doctype html><html><body style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1f2937;line-height:1.5">'
        f"<p>{who} invited you to the <strong>{ws}</strong> workspace on NADIA.</p>"
        f'<p><a href="{safe}" style="display:inline-block;padding:10px 18px;background:#0284c7;color:#ffffff;'
        'text-decoration:none;border-radius:6px;font-weight:bold">Accept the invitation</a></p>'
        f"<p>This link expires in {ttl_hours} hours and works once. If the button does not work, copy this address:<br>"
        f'<span style="word-break:break-all">{safe}</span></p>'
        "<p>If you did not expect this invitation, you can ignore this email.</p>"
        "</body></html>"
    )
    return subject, text, body


def deliver_invitation(settings: Settings, *, to: str, link: str, workspace_name: str, inviter_name: str) -> bool:
    """Sends the invitation link (P2-4). False when SMTP is not configured or the send failed: the inviter then copies
    the link by hand. The link is never logged (it is a one-time credential)."""
    if not settings.smtp_configured:
        return False
    subject, text, body = invitation_message(link, workspace_name=workspace_name, inviter_name=inviter_name,
                                             ttl_hours=settings.invitation_ttl_hours)
    return send_email(settings, to=to, subject=subject, text=text, html_body=body)
