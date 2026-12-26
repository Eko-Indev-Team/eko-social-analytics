"""ADS-L1. Offline by default. Emit allow-listed evidence only, never raw Graph responses."""
import argparse
import base64
from contextvars import ContextVar
import hmac
import json
import logging
import math
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory
from app.core.tenancy import bind_workspace
from app.models import TeamMember
from app.services.ads import eligibility
from app.services.ads.studio import compatibility, special_categories
from app.services.ads.studio.meta import MetaConfig, MetaStudioClient
from app.services.credentials.revocation import CONTRACTS, classify
from app.services.demo_policy import ensure_live, provider_writes
from app.services.facebook import business
from app.services.facebook.provider import FacebookClient
from app.services.permissions import has_permission
from app.services.instagram.connections import parse_signed_request

CONTRACTS_TO_PROBE = (
    "business_identity", "unified_login", "debug_token", "scopes", "token_lifetime",
    "pages", "ad_accounts", "webhook_subscription", "instagram_identity", "account_health",
    "spend_cap_units", "campaign_filter", "creative_filter", "status_readback", "special_categories",
    "india_opt_in", "reconciliation", "objective_optimization", "signed_callback", "write_timeout", "grant_removal",
)
VALIDATE = "validate_paused_campaign"


# A deserialized report cannot open a live network path. Set only inside the CLI
# after account, workspace, member and connection checks, reset even on exceptions.
_live_scope = ContextVar("live_verify_scope", default=None)


class Refused(RuntimeError):
    pass


def require(value):
    if not value:
        raise Refused("Verification authorization or identity check failed")


def authorize(asset, account, workspace, live, operation, allow_mutations, confirm):
    require(live and workspace and isinstance(asset, dict) and asset.get("workspace") == workspace)
    for key in ("account", "app", "page", "subject"):
        require(isinstance(asset.get(key), str) and re.fullmatch(r"[0-9]{1,32}", asset[key]))
    require(asset["account"] == account and asset.get("sandbox") is True)
    require(asset.get("flow") in ("unified", "business") and (operation == "read" or asset["flow"] == "business"))
    require(type(asset.get("expires")) in (int, float) and math.isfinite(asset["expires"]) and asset["expires"] > time.time())
    operations = asset.get("operations")
    require(isinstance(operations, list) and all(k in ("read", VALIDATE) for k in operations))
    for key in ("campaign", "business", "instagram"):
        if key in asset:
            require(isinstance(asset[key], str) and re.fullmatch(r"[0-9]{1,32}", asset[key]))
    if "expected_cap_minor" in asset:
        require(type(asset["expected_cap_minor"]) is int and asset["expected_cap_minor"] >= 0)
    if "reference" in asset:
        require(isinstance(asset["reference"], str) and re.fullmatch("[0-9a-f]{16}", asset["reference"]))
    if "categories" in asset:
        require(isinstance(asset["categories"], list) and all(isinstance(k, str) for k in asset["categories"]))
    for key in ("member", "connection", "ad_operation", "grant_event", "india_category"):
        if key in asset:
            require(isinstance(asset[key], str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", asset[key]))
    require(isinstance(asset.get("scopes", []), list) and all(isinstance(k, str) for k in asset.get("scopes", [])))
    require(operation in operations)
    require(operation == "read" or (operation == VALIDATE and allow_mutations))
    require(confirm(f"Type {account} {operation} for {workspace}: ") == f"{account} {operation}")


def local_checks():
    # Exercise actual Unit 4 and 5 contracts without loading credentials.
    key = secrets.token_hex(16)
    payload = base64.urlsafe_b64encode(b'{"algorithm":"HMAC-SHA256","user_id":"1"}').rstrip(b"=")
    signature = base64.urlsafe_b64encode(hmac.digest(key.encode(), payload, "sha256")).rstrip(b"=")
    require(parse_signed_request((signature + b"." + payload).decode(), key)["user_id"] == "1")
    # Timeout classification can be tested without intentionally timing out a live write.
    from app.models import AdsOperation
    from app.services.ads.operations import mark_unknown

    op = AdsOperation(state="in_progress", reconciliation=[])
    mark_unknown(op, "timeout", "Synthetic no-response classification")
    require(op.state == "unknown" and op.next_reconcile_at is not None)
    return {
        "write_timeout": {"source": "locally_validated", "state": op.state},
        "signed_callback": "locally_validated",
        "objective_optimization": compatibility.matrix(pixel_configured=True),
        "special_categories": special_categories.rules_out(),
        "grant_contracts": {key: "documented" if c.automated else "manual_only" for key, c in CONTRACTS.items()},
        "grant_removal": {"source": "mocked", "success": classify(httpx.Response(200, json=True)).outcome,
                          "ambiguous": classify(httpx.Response(503)).outcome},
    }


def probe(settings, token, asset, report, *, transport=None):
    """Probe only explicitly selected staging assets. No Graph text or secret enters evidence."""
    if transport is not None:
        require(isinstance(transport, httpx.MockTransport))
    else:
        require(_live_scope.get() is report and report.get("authorized") and report.get("operation") == "read"
                and report.get("account") == asset["account"] and report.get("app") == asset["app"])
    source = "mocked" if transport is not None else "live_verified"
    def check(name, ok):
        report["checks"][name] = source if ok else "inconclusive"
        return ok

    if asset["flow"] == "unified":
        require(settings.instagram_app_id == asset["app"])
        settings = settings.model_copy(update={"facebook_app_secret": settings.instagram_app_secret, "facebook_app_id": asset["app"]})
    fb = FacebookClient(settings, transport=transport)
    try:
        info = fb.token_info(token)
        require(check("debug_token", info.get("is_valid") is True and str(info.get("app_id")) == asset["app"]
                      and str(info.get("user_id")) == asset["subject"]))
        now = time.time()
        require(check("token_lifetime", all(type(info.get(k)) is int and (info[k] == 0 or info[k] > now)
                                            for k in ("expires_at", "data_access_expires_at"))))
        required = {"ads_read", "pages_show_list"} | set(asset.get("scopes", []))
        if report["operation"] == VALIDATE:
            required.add("ads_management")
        require(check("scopes", required <= set(info.get("scopes", []))))
        identity = fb.business_identity(token)
        require(check("business_identity", bool(identity.get("client_business_id")) and
              str(identity["client_business_id"]) == asset.get("business")))
    finally:
        fb.close()
    cfg = MetaConfig(token, settings.meta_ads_api_version, asset["account"], asset["page"])
    with MetaStudioClient(cfg, transport=transport, read_only=True) as reader:
        require(check("ad_accounts", any(str(a.get("account_id")) == asset["account"] for a in reader.ad_accounts())))
        raw = reader.account_health()
        require(str(raw.get("id")) == "act_" + asset["account"])
        health, _ = eligibility.account_checks(raw, None)
        check("account_health", all(c.status == eligibility.OK for c in health))
        report["health"] = {c.key: c.status for c in health}
        check("spend_cap_units", "expected_cap_minor" in asset and raw.get("currency") == "INR"
              and str(raw.get("spend_cap", "")).isdigit() and int(raw["spend_cap"]) == asset["expected_cap_minor"])
        pages = reader.list_edge("me/accounts", "id,instagram_business_account")
        require(check("pages", any(p.get("id") == asset["page"] for p in pages)))
        ig = asset.get("instagram")
        linked = bool(ig and any(p.get("id") == asset["page"] and
                                  (p.get("instagram_business_account") or {}).get("id") == ig for p in pages))
        actors = reader.list_edge(reader.account + "/instagram_accounts", "id")
        check("instagram_identity", linked and any(p.get("id") == ig for p in actors))
        if asset.get("flow") == "unified":
            require(check("unified_login", linked and info.get("type") == "SYSTEM_USER"))
        subscriptions = reader.list_edge(asset["page"] + "/subscribed_apps", "id,subscribed_fields")
        check("webhook_subscription", any(a.get("id") == asset["app"] and a.get("subscribed_fields") for a in subscriptions))
        for edge, test in (("campaigns", "campaign_filter"), ("adcreatives", "creative_filter")):
            reference = asset.get("reference", report["run"])
            require(re.fullmatch("[0-9a-f]{16}", reference))
            marker = "[LIVEVERIFY-" + reference + "]"
            rows = reader.list_edge(reader.account + "/" + edge, "id,name",
                                    filtering=[{"field": "name", "operator": "CONTAIN", "value": marker}])
            check(test, bool(rows) and all(marker in row.get("name", "") for row in rows))
        if asset.get("campaign"):
            require(re.fullmatch("[0-9]+", asset["campaign"]))
            record = reader.read_object(asset["campaign"], "account_id,status,effective_status,special_ad_categories,objective")
            require(record.get("account_id") == asset["account"])
            check("status_readback", bool(record.get("status") and record.get("effective_status")))
            check("special_categories", record.get("special_ad_categories") == asset.get("categories", []))
            if asset.get("expected_status") in ("PAUSED", "ACTIVE"):
                check("reconciliation", record.get("status") == asset["expected_status"])
            sets = reader.list_edge(asset["campaign"] + "/adsets", "optimization_goal,billing_event,regional_regulated_categories")
            if "india_category" in asset:
                check("india_opt_in", bool(sets) and all(asset["india_category"] in
                      (s.get("regional_regulated_categories") or []) for s in sets))
            pairs = {(c["metaObjective"], c["optimizationGoal"], c["billingEvent"])
                     for c in compatibility.matrix(pixel_configured=True) if c["optimizationGoal"]}
            check("objective_optimization", bool(sets) and all(
                (record.get("objective"), s.get("optimization_goal"), s.get("billing_event")) in pairs for s in sets))
    return cfg


def validate_campaign(db, settings, asset, report, cfg, *, transport=None):
    """No activation, budget, real creation, grant deletion or retries. Sandbox proof is mandatory."""
    ws = asset["workspace"]
    # A report is evidence, never authority. Until Meta documents positive sandbox
    # proof and validate_only support, no caller may construct a live write.
    require(isinstance(transport, httpx.MockTransport))
    require(asset.get("flow") == "business" and asset.get("sandbox") is True and asset.get("expires", 0) > time.time())
    require(report["operation"] == VALIDATE and report["authorized"] and cfg.account_id == asset["account"])
    require(VALIDATE in asset.get("operations", []) and cfg.page_id == asset["page"])
    require(all(report["checks"][k] in ("live_verified", "mocked") for k in
                ("business_identity", "account_health", "debug_token", "scopes", "ad_accounts", "pages")))
    with MetaStudioClient(cfg, transport=transport, read_only=True) as reader:
        proof = reader.read_object("act_" + cfg.account_id, "id,is_sandbox")
        require(proof.get("id") == "act_" + cfg.account_id and proof.get("is_sandbox") is True)
    eligibility.lock_workspace_spending(db, ws)
    eligibility.evaluate(db, settings, None, workspace_id=ws, action="publish", transport=transport).raise_if_blocked()
    body = {"name": "[LIVEVERIFY-" + report["run"] + "]", "execution_options": ["validate_only"],
            "status": "PAUSED", "objective": "OUTCOME_TRAFFIC", **special_categories.campaign_fields([])}
    report["validation"] = "unknown"
    with provider_writes(db, ws, "ads.write"), MetaStudioClient(cfg, transport=transport) as writer:
        result = writer._request("POST", "/" + writer.account + "/campaigns", json=body)
    if re.fullmatch("[0-9]+", str(result.get("id", ""))):
        report["cleanup"].append({"id": str(result["id"]), "name": body["name"]})
    if result.get("success") is True and not report["cleanup"]:
        report["validation"] = "mocked" if transport else "live_verified"


def observe_journals(db, asset, report):
    """Read existing, workspace-bound evidence. Never provoke a timeout or remove a grant to collect a sample."""
    from app.models import AdsOperation, CredentialRevocation
    from app.services.credentials.revocation import grant_hash

    if asset.get("grant_event"):
        event = db.get(CredentialRevocation, asset["grant_event"])
        require(event and event.workspace_id == asset["workspace"])
        require(event.grant_hash == grant_hash(asset["app"], asset["subject"]))
        sources = {item.get("source") for item in event.evidence}
        if "signed_callback" in sources and event.reason == "deauthorization_callback":
            report["checks"]["signed_callback"] = "locally_validated"
        if "provider_response" in sources and event.contract == "facebook_user_permissions":
            report["checks"]["grant_removal"] = "locally_validated"
            report["observed_grant_state"] = event.state
    if asset.get("ad_operation"):
        op = db.get(AdsOperation, asset["ad_operation"])
        require(op and op.workspace_id == asset["workspace"] and
                (op.ad_account_id or "").removeprefix("act_") == asset["account"])
        if any(e.get("result") == "unknown" and (e.get("detail") or {}).get("error_class") in
               ("timeout", "write_timeout", "read_timeout") for e in op.reconciliation or []):
            report["checks"]["write_timeout"] = "locally_validated"
        report["observed_ad_state"] = op.state


def evidence(report, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / report["run"]
    with path.with_suffix(".json").open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    with path.with_suffix(".md").open("x", encoding="utf-8") as f:
        f.write("# ADS-L1 evidence\n\n" + "\n".join(f"* {k} — {v}" for k, v in report.items() if k not in ("local", "checks")))
        f.write("\n\n| Contract | Evidence |\n|---|---|\n")
        for key, value in report["checks"].items():
            f.write(f"| {key} | {value} |\n")


def new_report(operation="offline"):
    return {"run": secrets.token_hex(8), "date": datetime.now(timezone.utc).isoformat(), "operation": operation,
            "authorized": False, "cleanup": [], "checks": dict.fromkeys(CONTRACTS_TO_PROBE, "not_run"), "local": local_checks()}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--allow-mutations", action="store_true")
    parser.add_argument("--operation", choices=["read", VALIDATE], default="read")
    parser.add_argument("--workspace")
    parser.add_argument("--allow-list", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    report = new_report(args.operation if args.live else "offline")
    if not args.live:
        require(not args.allow_mutations and args.operation == "read")
        evidence(report, args.output)
        return
    require(args.allow_list and os.environ.get("LIVE_VERIFY_AUTHORIZATION") == "approved-staging")
    account = os.environ.get("LIVE_VERIFY_AD_ACCOUNT", "")
    require(args.operation == "read" and not args.allow_mutations)
    def unique_keys(pairs):
        require(len(dict(pairs)) == len(pairs))
        return dict(pairs)
    allowlist = json.loads(args.allow_list.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    require(isinstance(allowlist, dict))
    asset = allowlist.get(account, {})
    authorize(asset, account, args.workspace, args.live, args.operation, args.allow_mutations, input)
    for key in ("member", "business"):
        require(isinstance(asset.get(key), str) and asset[key])
    if asset["flow"] == "unified":
        require(asset.get("connection") and asset.get("instagram"))
    require(asset["member"] == os.environ.get("LIVE_VERIFY_APPROVED_MEMBER"))
    require(args.workspace == os.environ.get("LIVE_VERIFY_APPROVED_WORKSPACE"))
    settings = get_settings()
    app_id = settings.instagram_app_id if asset["flow"] == "unified" else settings.facebook_app_id
    require(settings.app_env != "production" and app_id == asset["app"])
    require(re.fullmatch(r"v[0-9]+[.][0-9]+", settings.meta_ads_api_version))
    prior_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    report.update(app=asset["app"], account=account, version=settings.meta_ads_api_version)
    try:
        engine = build_engine(settings)
        with build_session_factory(engine)() as db:
            bind_workspace(db, args.workspace)
            ensure_live(db, args.workspace)
            member = db.get(TeamMember, asset["member"], with_for_update={"read": True})
            require(member and member.status == "active" and has_permission(member.access.value, "accounts:manage")
                    and has_permission(member.access.value, "ads:manage"))
            observe_journals(db, asset, report)
            if asset["flow"] == "unified":
                from app.models import InstagramConnection, InstagramToken
                from app.services.instagram.crypto import TokenCipher

                ig = db.get(InstagramConnection, asset["connection"], with_for_update=True)
                require(ig and ig.auth_mode == "unified" and ig.status == "connected" and ig.ig_user_id == asset["instagram"]
                        and ig.provider_user_id == asset["subject"])
                stored = db.get(InstagramToken, ig.id)
                require(stored)
                token = TokenCipher.from_settings(settings).decrypt(stored.ciphertext, stored.key_version)
            else:
                row = business.connection(db, args.workspace, lock=True)
                require(row and row.page_id == asset["page"] and row.ad_account_id.removeprefix("act_") == account
                        and row.provider_user_id == asset["subject"])
                token = business.credential(row, settings, "ads_management" if args.operation == VALIDATE else "ads_read")
            report["authorized"] = True
            scope = _live_scope.set(report)
            try:
                probe(settings, token, asset, report)
            finally:
                _live_scope.reset(scope)
    except Exception:
        report["execution"] = "stopped"
        raise SystemExit("Verification stopped. Review sanitized evidence.") from None
    finally:
        logging.disable(prior_logging)
        evidence(report, args.output)


if __name__ == "__main__":
    main()
