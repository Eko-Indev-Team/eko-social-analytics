"""Run the staging verifier entirely on synthetic contracts."""
import json
import socket
import time

import httpx
import pytest

from app.services.ads.studio.meta import MetaConfig, MetaStudioClient, ReadOnlyViolation
from scripts.live_verify import __main__ as h
from .test_facebook import APP_ID, fb_settings


def approved():
    return dict(app=APP_ID, account="22", page="33", subject="44", instagram="55", workspace="stage", sandbox=True,
                expires=time.time() + 100, operations=["read", h.VALIDATE], business="66", expected_cap_minor=200,
                flow="unified", campaign="77")


def test_offline(tmp_path):
    h.main(["--output", str(tmp_path)])
    report = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert set(report["checks"].values()) == {"not_run"}
    assert report["local"]["grant_removal"]["ambiguous"] == "unknown"
    assert "live_verified" not in next(tmp_path.glob("*.md")).read_text()


@pytest.mark.parametrize("invalid", ["account", "workspace", "sandbox", "expires", "operations", "confirmation", "live", "flag"])
def test_mutation_gate(invalid):
    asset = {**approved(), "flow": "business"}
    if invalid in asset:
        asset[invalid] = None if invalid != "expires" else 0
    with pytest.raises(h.Refused):
        h.authorize(asset, "22", "stage", invalid != "live", h.VALIDATE, invalid != "flag",
                    lambda _: "" if invalid == "confirmation" else "22 " + h.VALIDATE)


def test_read_only_client():
    with MetaStudioClient(MetaConfig("synthetic", "v26.0", "22", "33"), read_only=True,
                          transport=httpx.MockTransport(lambda _: pytest.fail("sent"))) as client:
        with pytest.raises(ReadOnlyViolation):
            client.set_status("77", "ACTIVE")


def test_read_probes(db_url, tmp_path):
    report = h.new_report("read")
    def respond(req):
        assert req.method == "GET"
        path = req.url.path.split("/")[-1]
        body = {
            "debug_token": {"data": {"is_valid": True, "app_id": APP_ID, "user_id": "44", "type": "SYSTEM_USER",
                                     "scopes": ["ads_read", "pages_show_list"], "expires_at": 0, "data_access_expires_at": 0}},
            "me": {"client_business_id": "66"},
            "adaccounts": {"data": [{"account_id": "22"}]},
            "act_22": {"id": "act_22", "currency": "INR", "amount_spent": "5", "spend_cap": "200",
                       "account_status": 1, "disable_reason": 0},
            "accounts": {"data": [{"id": "33", "instagram_business_account": {"id": "55"}}]},
            "instagram_accounts": {"data": [{"id": "55"}]},
            "subscribed_apps": {"data": [{"id": APP_ID, "subscribed_fields": ["feed"]}]},
            "77": {"account_id": "22", "status": "PAUSED", "effective_status": "PAUSED", "special_ad_categories": []},
            "adsets": {"data": []},
        }
        if path in ("campaigns", "adcreatives"):
            marker = json.loads(req.url.params["filtering"])[0]["value"]
            return httpx.Response(200, json={"data": [{"name": marker + " sensitive"}]})
        return httpx.Response(200, json=body[path])
    h.probe(fb_settings(db_url, instagram_app_id=APP_ID), "private-test-value", approved(), report, transport=httpx.MockTransport(respond))
    assert report["checks"]["campaign_filter"] == report["checks"]["unified_login"] == "mocked"
    assert report["checks"]["objective_optimization"] == "inconclusive"
    from types import SimpleNamespace
    from app.services.credentials.revocation import grant_hash

    sample = SimpleNamespace(workspace_id="stage", grant_hash=grant_hash(APP_ID, "44"), contract="facebook_user_permissions",
                             state="unknown", evidence=[{"source": "provider_response"}])
    db = SimpleNamespace(get=lambda model, rid: sample)
    h.observe_journals(db, {**approved(), "grant_event": "test"}, report)
    assert report["checks"]["grant_removal"] == "locally_validated"
    with pytest.raises(h.Refused):
        h.observe_journals(db, {**approved(), "grant_event": "test", "workspace": "another"}, report)
    h.evidence(report, tmp_path)
    for path in tmp_path.iterdir():
        assert all(v not in path.read_text() for v in ("private-test-value", "sensitive", "live_verified"))


def test_no_live_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("LIVE_VERIFY_AUTHORIZATION", raising=False)
    with pytest.raises(h.Refused):
        h.main(["--output", str(tmp_path), "--live"])
    assert not list(tmp_path.iterdir())


def test_guard_installed():
    assert socket.socket.connect.__module__.endswith("conftest")


@pytest.mark.parametrize("sandbox,eligible", [(False, True), (True, False), (True, True)])
def test_validation_requires_provider_proof_and_unit5(monkeypatch, sandbox, eligible):
    from contextlib import nullcontext

    from app.services import demo_policy

    asset = {**approved(), "flow": "business"}
    h.authorize(asset, "22", "stage", True, h.VALIDATE, True, lambda _: "22 " + h.VALIDATE)
    report = h.new_report(h.VALIDATE)
    report.update(authorized=True, checks=dict.fromkeys(h.CONTRACTS_TO_PROBE, "mocked"))
    calls = []
    def send(request):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"id": "act_22", "is_sandbox": sandbox})
        body = json.loads(request.content)
        assert body["status"] == "PAUSED" and body["execution_options"] == ["validate_only"]
        assert body["name"].startswith("[LIVEVERIFY-") and "daily_budget" not in body
        return httpx.Response(200, json={"success": True})

    class Decision:
        def raise_if_blocked(self):
            if not eligible:
                raise h.Refused()
    monkeypatch.setattr(h.eligibility, "evaluate", lambda *a, **kw: Decision())
    monkeypatch.setattr(h.eligibility, "lock_workspace_spending", lambda *a: None)
    # Simulate a live, scoped workspace. Keep the provider-boundary assertion active.
    monkeypatch.setattr(demo_policy, "ensure_provider_writes_allowed", lambda *a, **kw: None)
    context = nullcontext() if sandbox and eligible else pytest.raises(h.Refused)
    with context:
        h.validate_campaign(None, None, asset, report, MetaConfig("mock", "v26.0", "22", "33"),
                            transport=httpx.MockTransport(send))
    assert calls == (["GET", "POST"] if sandbox and eligible else ["GET"])


def test_report_cannot_authorize_a_real_write():
    asset = {**approved(), "flow": "business"}
    report = h.new_report(h.VALIDATE)
    report.update(authorized=True, checks=dict.fromkeys(h.CONTRACTS_TO_PROBE, "live_verified"))
    with pytest.raises(h.Refused):
        h.validate_campaign(None, None, asset, report, MetaConfig("mock", "v26.0", "22", "33"))


def test_forged_report_cannot_authorize_live_reads():
    report = h.new_report("read")
    report.update(authorized=True, app=APP_ID, account="22")
    with pytest.raises(h.Refused):
        h.probe(None, "unused", approved(), report)


def test_unverified_read_requires_authorization():
    with pytest.raises(h.Refused):
        h.probe(None, "", approved(), h.new_report())
