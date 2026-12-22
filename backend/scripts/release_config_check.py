"""Release configuration check (Batch 11, REL-CFG-1): read-only, never prints a secret value, contacts nothing.

    python -m scripts.release_config_check                          # the API's own environment (on the server)
    python -m scripts.release_config_check --env-file deploy.env.test  # a candidate file instead of backend/.env

It builds ``Settings`` exactly as the API does (so the production startup guards in ``app/core/config.py`` run first)
and then reports what those guards do not cover:

* OAuth redirect URIs (Google, Instagram, Facebook) on the same origin as the API's public address, under the API
  prefix (a mismatch only shows up as a failed live sign-in otherwise);
* switches that must stay off until Eko or Meta approves them (messaging, Human Agent tag, grant revocation at Meta,
  destructive privacy purges, legal-hold release, external AI processing, third-party images);
* the legacy server ad token (X-7) and missing e-mail delivery for invitations.

Exit code 0 = no FAIL (WARN lines still need a person to look), 1 = at least one FAIL, 2 = settings refused to load.
This checks configuration only: it is not live verification of Meta or Google.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from urllib.parse import urlparse

from pydantic import ValidationError

from app.core.config import Settings


@dataclass(frozen=True)
class Finding:
    level: str  # "FAIL" | "WARN" | "OK"
    code: str
    message: str


# Switch -> the approval it waits for (docs/RELEASE_READINESS.md "External approvals").
APPROVAL_GATED: tuple[tuple[str, str], ...] = (
    ("messaging_enabled", "Messaging data policy (legal) and Meta Advanced Access for pages_messaging / instagram_manage_messages"),
    ("messaging_human_agent_approved", "Meta Human Agent permission for the app"),
    ("meta_grant_revocation_enabled", "Live verification of grant removal at Meta on a test user"),
    ("privacy_purge_enabled", "Eko legal approval of retention periods (D-1)"),
    ("privacy_hold_release_enabled", "Eko decision on who may release a legal hold (D-1)"),
)


def _origin(url: str) -> tuple[str, str]:
    parsed = urlparse(url)
    return parsed.scheme.lower(), (parsed.netloc or "").lower()


def check(settings: Settings) -> list[Finding]:
    findings: list[Finding] = []
    public = settings.api_public_url or settings.frontend_url
    prefix = "/" + settings.api_prefix.strip("/")
    redirects: list[tuple[str, str | None]] = [
        ("GOOGLE_REDIRECT_URI", settings.google_callback_url if settings.google_configured else None),
        ("INSTAGRAM_REDIRECT_URI", settings.instagram_redirect_uri),
        ("FACEBOOK_REDIRECT_URI", settings.facebook_redirect_uri),
    ]
    for name, uri in redirects:
        if not uri:
            findings.append(Finding("OK", "OAUTH-UNSET", f"{name}: not configured (that sign-in or connection is off)"))
            continue
        if _origin(uri) != _origin(public):
            findings.append(Finding("FAIL", "OAUTH-ORIGIN",
                                    f"{name} is on {_origin(uri)[1] or '?'}, not on the API's public origin {_origin(public)[1] or '?'}"))
        elif prefix not in urlparse(uri).path:
            findings.append(Finding("WARN", "OAUTH-PREFIX", f"{name} path does not contain the API prefix {prefix}"))
        else:
            findings.append(Finding("OK", "OAUTH-ORIGIN", f"{name}: same origin as the API, under {prefix}"))
    if settings.app_env == "production" and not settings.api_public_url:
        findings.append(Finding("WARN", "OAUTH-PUBLIC-URL",
                                "API_PUBLIC_URL is unset: the Google callback is derived from FRONTEND_URL; register exactly that URL at Google"))

    if settings.nadia_integration_mode == "live":
        findings.append(Finding("WARN", "INTEGRATION-LIVE",
                                "NADIA_INTEGRATION_MODE=live: writes reach Meta (posts, comments, ads); needs written release approval"))
    else:
        findings.append(Finding("OK", "INTEGRATION-RO", "NADIA_INTEGRATION_MODE=read_only: no writes reach Meta"))
    for field, approval in APPROVAL_GATED:
        if getattr(settings, field):
            findings.append(Finding("WARN", "GATED-ON", f"{field.upper()} is ON: needs {approval}"))
        else:
            findings.append(Finding("OK", "GATED-OFF", f"{field.upper()} is off"))
    if settings.ai_provider != "none":
        findings.append(Finding("WARN", "AI-EXTERNAL",
                                f"AI_PROVIDER={settings.ai_provider}: external AI processing of customer data needs Eko approval (D-2)"))
    if settings.ad_studio_image_provider != "none":
        findings.append(Finding("WARN", "THIRD-PARTY-IMAGES", f"AD_STUDIO_IMAGE_PROVIDER={settings.ad_studio_image_provider}: third-party service"))
    if settings.meta_ads_access_token is not None:
        findings.append(Finding("WARN", "LEGACY-ADS-TOKEN", "META_ADS_ACCESS_TOKEN is set (X-7 legacy credential); prefer the business connection"))
    if not settings.smtp_configured:
        findings.append(Finding("WARN", "NO-EMAIL", "SMTP is not configured: invitations and password resets send no e-mail"))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Release configuration check (read-only, prints no secrets)")
    parser.add_argument("--env-file", help="read this file instead of backend/.env (process environment still applies)")
    args = parser.parse_args(argv if argv is not None else [])
    try:
        settings = (Settings(_env_file=args.env_file) if args.env_file  # type: ignore[call-arg]
                    else Settings())  # type: ignore[call-arg]  # values come from the environment
    except ValidationError as exc:
        # Only the rule messages: str(exc) would also echo the input values, which can be secrets.
        for error in exc.errors(include_input=False, include_url=False):
            loc = ".".join(str(part) for part in error['loc']).upper() or "SETTINGS"
            print(f"FAIL SETTINGS-REFUSED     the API would not start: {loc}: {error['msg']}")
        return 2
    findings = check(settings)
    for f in findings:
        print(f"{f.level:<4} {f.code:<18} {f.message}")
    print("Configuration check only; not live verification.")
    return 1 if any(f.level == "FAIL" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
