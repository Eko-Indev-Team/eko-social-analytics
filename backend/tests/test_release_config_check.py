"""REL-CFG-1 (Batch 11): the release configuration check reports redirect-origin mismatches and approval-gated switches,
and never prints a secret. Synthetic settings only; nothing is contacted."""
from __future__ import annotations

import pytest

from scripts import release_config_check as rcc

from .conftest import UNREACHABLE_DB, make_settings

SECRET = "s3cr3t-value-that-must-never-be-printed-0123456789"
FB = dict(facebook_app_id="1234567890", facebook_app_secret=SECRET)


def codes(findings, level):
    return {f.code for f in findings if f.level == level}


def test_redirects_on_the_api_origin_pass():
    s = make_settings(UNREACHABLE_DB, frontend_url="https://nadia.example.com",
                      facebook_redirect_uri="https://nadia.example.com/api/v1/integrations/facebook/callback", **FB)
    findings = rcc.check(s)
    assert "OAUTH-ORIGIN" in codes(findings, "OK")
    assert not codes(findings, "FAIL")


def test_redirect_on_another_host_fails():
    s = make_settings(UNREACHABLE_DB, frontend_url="https://nadia.example.com",
                      facebook_redirect_uri="https://other.example.org/api/v1/integrations/facebook/callback", **FB)
    findings = rcc.check(s)
    assert "OAUTH-ORIGIN" in codes(findings, "FAIL")


def test_redirect_outside_the_api_prefix_warns():
    s = make_settings(UNREACHABLE_DB, frontend_url="https://nadia.example.com",
                      facebook_redirect_uri="https://nadia.example.com/integrations/facebook/callback", **FB)
    assert "OAUTH-PREFIX" in codes(rcc.check(s), "WARN")


@pytest.mark.parametrize("field", [f for f, _ in rcc.APPROVAL_GATED])
def test_every_approval_gated_switch_is_reported_when_on(field):
    off = rcc.check(make_settings(UNREACHABLE_DB))
    assert any(f.code == "GATED-OFF" and field.upper() in f.message for f in off)
    on = rcc.check(make_settings(UNREACHABLE_DB, **{field: True}))
    assert any(f.code == "GATED-ON" and field.upper() in f.message for f in on)


def test_live_integration_mode_and_legacy_token_are_warned():
    s = make_settings(UNREACHABLE_DB, nadia_integration_mode="live", meta_ads_access_token=SECRET)
    warns = codes(rcc.check(s), "WARN")
    assert {"INTEGRATION-LIVE", "LEGACY-ADS-TOKEN"} <= warns
    ro = make_settings(UNREACHABLE_DB, nadia_integration_mode="read_only")
    assert "INTEGRATION-RO" in codes(rcc.check(ro), "OK")


def test_cli_never_prints_secrets(monkeypatch, capsys):
    monkeypatch.setattr(rcc, "Settings", lambda: make_settings(UNREACHABLE_DB, meta_ads_access_token=SECRET,
                                                               frontend_url="https://nadia.example.com", **FB,
                                                               facebook_redirect_uri="https://x.example.org/api/v1/integrations/facebook/callback"))
    assert rcc.main() == 1
    out = capsys.readouterr().out
    assert SECRET not in out and "OAUTH-ORIGIN" in out and "not live verification" in out


def test_cli_refused_settings_print_rules_not_values(monkeypatch, capsys):
    from app.core.config import Settings

    monkeypatch.setattr(rcc, "Settings", lambda: Settings(  # type: ignore[call-arg]
        _env_file=None, database_url=UNREACHABLE_DB, app_env="production", secret_key="changeme-" + SECRET, cookie_secure=False))
    assert rcc.main() == 2
    out = capsys.readouterr().out
    assert "SETTINGS-REFUSED" in out and "COOKIE_SECURE" in out
    assert SECRET not in out
