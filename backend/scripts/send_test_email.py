"""Send one test email with the SMTP settings in backend/.env (checks SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASSWORD / SMTP_FROM).

    python -m scripts.send_test_email someone@eko.co.in

Prints which server and mode are used (never the password) and whether the message was accepted.
"""

from __future__ import annotations

import argparse
import smtplib
import sys

from app.core.config import get_settings
from app.services.mailer import send_email


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("to", help="recipient address")
    args = parser.parse_args()
    if "@" not in args.to:
        print("Give a full email address.", file=sys.stderr)
        return 2
    settings = get_settings()
    if not settings.smtp_configured:
        print("SMTP is not configured: set SMTP_HOST and SMTP_FROM (or SMTP_USER) in backend/.env.", file=sys.stderr)
        return 1
    mode = "implicit TLS" if settings.smtp_port == 465 else ("STARTTLS" if settings.smtp_use_starttls else "no TLS")
    print(f"Sending through {settings.smtp_host}:{settings.smtp_port} ({mode}), "
          f"login {'as ' + settings.smtp_username if settings.smtp_username and settings.smtp_password else 'skipped'}.")
    try:
        send_email(settings, to=args.to, subject="SocialBoard SMTP test",
                   text="This is a test message from SocialBoard. If you can read it, password reset emails will be delivered.\n",
                   html_body="<p>This is a test message from <b>SocialBoard</b>. If you can read it, password reset emails will be delivered.</p>",
                   raise_errors=True)
    except smtplib.SMTPAuthenticationError as exc:
        print(f"Login refused by the server ({exc.smtp_code}). Check SMTP_USER / SMTP_PASSWORD (Gmail needs an app password).", file=sys.stderr)
        return 1
    except (smtplib.SMTPException, OSError) as exc:
        print(f"Sending failed: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"Accepted by the SMTP server for {args.to}. Check the inbox (and spam folder).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
