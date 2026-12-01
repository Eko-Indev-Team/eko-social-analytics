"""Outgoing email over SMTP (transactional messages only, e.g. password reset).

* Configured with SMTP_HOST / SMTP_PORT / SMTP_USERNAME / SMTP_PASSWORD / SMTP_FROM / SMTP_STARTTLS.
  Port 465 uses implicit TLS; otherwise STARTTLS is used when SMTP_STARTTLS is true (the default).
* Without SMTP the message is not sent. In APP_ENV=development the password-reset link is logged at WARNING with a
  "DEV ONLY" prefix so local sign-in can be tested; in every other environment only "not configured" is logged.
* Message bodies (which contain single-use links) are never logged in production, and failures log only the error type.
"""

from __future__ import annotations

import html
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr

from app.core.config import Settings

logger = logging.getLogger("socialboard.mail")


def send_email(settings: Settings, *, to: str, subject: str, text: str, html_body: str | None = None, raise_errors: bool = False) -> bool:
    """Sends one email. Returns False (and logs why, without the content) when it could not be sent."""
    if not settings.smtp_configured:
        logger.warning("Email not sent: SMTP is not configured (set SMTP_HOST and SMTP_FROM).")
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
    subject = "Reset your SocialBoard password"
    text = (
        "Someone (hopefully you) asked to reset the password for your SocialBoard account.\n\n"
        f"Open this link to choose a new password. It expires in {ttl_minutes} minutes and works once:\n\n{link}\n\n"
        "If you did not ask for this, you can ignore this email. Your password stays the same.\n"
    )
    safe = html.escape(link, quote=True)
    body = (
        '<!doctype html><html><body style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1f2937;line-height:1.5">'
        "<p>Someone (hopefully you) asked to reset the password for your SocialBoard account.</p>"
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
