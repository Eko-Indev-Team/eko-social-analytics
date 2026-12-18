"""``ops_watchdog`` — NADIA's health check (agent #10 in docs/AGENTS_PLAN.md). L2 by default: it only notifies.

Every 15 minutes it reads NADIA's own tables and raises one ``notify`` action per problem:

* Instagram tokens expiring within the workspace's ``thresholds.tokenExpiryDays`` (default 7) or already expired;
  Facebook Page connections that expired. The scheduled credential revalidation (``app.services.credentials.health``)
  raises the same core events with the same keys (``reauth_key`` / ``token_expiring_key``, both carrying the
  credential generation), so a member gets one notice whichever side notices first;
* failed or stuck syncs (``instagram_sync_runs``, Facebook Page sync errors, Meta ``ads_sync_runs``);
* permissions missing on a connection;
* Meta ads spend spike: last 24 h above 1.5× the 7-day daily average — only with 7 days of its own spend observations;
* live lead-form ads with zero leads in 24 h (only when the Meta data is fresh);
* worker or beat heartbeat stale (only when background work is configured).

Each issue has a stable fingerprint, so an unresolved problem is raised once per dedupe window (24 h by default),
not on every run. Numbers come only from the tables above; when there is no data the check is skipped and the
snapshot says why (``notes``) — never a guessed number.

AI (exception only, ``ai`` setting, **off by default**): for a sync error code NADIA does not know, one short
plain-language explanation is added to the alert. Known codes never go to AI.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.core.config import FACEBOOK_REQUIRED_SCOPES
from app.models import AdsLead, AdsMetaAd, AdsSyncRun, AgentRun, FacebookPage, InstagramConnection, InstagramSyncRun, WorkerHeartbeat
from app.models.enums import IgConnectionStatus
from app.services.ads import sync as ads_sync
from app.services.common import IST
from app.services.notification_events import ads_sync_failed_key, reauth_key, sync_failed_key, token_expiring_key

from .base import Agent, AgentContext, ProposedAction

TOKEN_WARN_DAYS = 7
IG_STUCK_QUEUED_MINUTES = 30
ADS_STUCK_MINUTES = 60
SPIKE_FACTOR = 1.5
ADS_FRESH_HOURS = 6
WORKER_STALE_SECONDS = 180
# Error codes / categories NADIA itself writes or explains already; anything else may get an AI explanation (when enabled).
KNOWN_ERROR_CODES = frozenset({
    "token_invalid", "token_expired", "permission_missing", "permission_denied", "rate_limited", "timeout", "network_error",
    "connection_unavailable", "connection_disconnected", "worker_lost", "internal_error", "not_configured", "integration_disabled",
    "meta_error", "processing_timeout", "ads_not_configured", "ads_workspace_unresolved", "background_sync_unavailable",
    "facebook_page_not_connected", "image_service_error", "publishing_unavailable", "no_leads", "provider_unavailable", "provider_auth",
    "auth", "unknown", "server_error", "invalid_response", "not_found",
})

FIX_LINKS = {
    "instagram": ("/settings?tab=instagram", "Reconnect Instagram"),
    "facebook": ("/facebook", "Open Facebook Page settings"),
    "ads": ("/ads", "Open Ads"),
    "background": ("/settings?tab=data-sync", "Check background sync"),
}


def _val(value: Any) -> Any:
    return getattr(value, "value", value)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)  # Meta's "+0000"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _ist(value: datetime) -> str:
    return value.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def _money(value: float) -> str:
    return f"₹{value:,.2f}"


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


class OpsWatchdog(Agent):
    key = "ops_watchdog"
    title = "Ops watchdog"
    description = ("Health checks every 15 minutes: expiring tokens, failed or stuck syncs, missing Meta permissions, spend spikes, "
                   "live ads with no leads, and a stale worker or scheduler. Alerts in-app and by email with the fix.")
    required_sources = ()
    optional_sources = ("smtp", "meta_ads", "instagram", "facebook_page")
    tools = ("notify",)
    default_schedule = "every 15m"
    default_autonomy = 2
    default_enabled = True
    default_limits = {"max_actions_per_run": 15, "daily_action_cap": 60, "dedupe_hours": 24, "action_ttl_hours": 48,
                      "quiet_hours": {"start": "22:00", "end": "07:00"}}
    default_settings = {"ai": False}  # optional: explain unknown error codes
    implemented = True
    ai_capable = True
    trigger_label = "Every 15 min"
    minutes_saved_per_action = 10.0

    # ------------------------------------------------------------------------------------------------ collect
    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, settings, now = ctx.db, ctx.settings, ctx.now
        notes: list[str] = []

        ig_wanted = set(settings.instagram_requested_scopes)
        instagram = [{
            "id": c.id, "username": c.username, "status": _val(c.status), "tokenExpiresAt": _iso(c.token_expires_at),
            "credentialGeneration": c.credential_generation or 0,
            "lastSyncStatus": c.last_sync_status, "lastSyncedAt": _iso(c.last_synced_at), "lastErrorCode": c.last_error_code,
            "missingScopes": sorted(ig_wanted - set(c.granted_scopes or [])),
        } for c in db.scalars(select(InstagramConnection).where(InstagramConnection.status != IgConnectionStatus.disconnected)
                              .order_by(InstagramConnection.id))]
        if not instagram:
            notes.append("No Instagram account connected: Instagram checks skipped.")

        fb_wanted = FACEBOOK_REQUIRED_SCOPES if settings.facebook_config_id else tuple(settings.facebook_oauth_scopes)
        pages = [{
            "id": p.id, "name": p.name, "status": p.status, "lastSyncedAt": _iso(p.last_synced_at), "lastErrorCode": p.last_error_code,
            "credentialGeneration": p.credential_generation or 0,
            "lastError": (p.last_error or "")[:300] or None,
            "missingScopes": [s for s in dict.fromkeys(fb_wanted) if s not in set(p.granted_scopes or [])],
        } for p in db.scalars(select(FacebookPage).where(FacebookPage.status != "disconnected").order_by(FacebookPage.id))]
        if not pages:
            notes.append("No Facebook Page connected: Facebook checks skipped.")

        ig_runs: list[dict[str, Any]] = []
        for conn in instagram:
            latest = db.scalars(select(InstagramSyncRun).where(InstagramSyncRun.connection_id == conn["id"])
                                .order_by(InstagramSyncRun.queued_at.desc()).limit(1)).first()
            if latest is not None:
                ig_runs.append({"id": latest.id, "connectionId": conn["id"], "status": _val(latest.status),
                                "queuedAt": _iso(latest.queued_at), "startedAt": _iso(latest.started_at), "finishedAt": _iso(latest.finished_at),
                                "leaseExpiresAt": _iso(latest.lease_expires_at), "errorCategory": latest.error_category})

        ads_runs: list[dict[str, Any]] = []
        for kind in ("meta", "signups"):
            latest = db.scalars(select(AdsSyncRun).where(AdsSyncRun.kind == kind).order_by(AdsSyncRun.queued_at.desc()).limit(1)).first()
            if latest is not None:
                ads_runs.append({"id": latest.id, "kind": kind, "status": latest.status, "queuedAt": _iso(latest.queued_at),
                                 "startedAt": _iso(latest.started_at), "finishedAt": _iso(latest.finished_at),
                                 "leaseExpiresAt": _iso(latest.lease_expires_at), "errorCode": latest.error_code})
        last_meta_ok = db.scalars(select(AdsSyncRun.finished_at).where(AdsSyncRun.kind == "meta", AdsSyncRun.status == "succeeded")
                                  .order_by(AdsSyncRun.finished_at.desc()).limit(1)).first()

        ads = list(db.scalars(select(AdsMetaAd)))
        connection = ads_sync.source_state(db, settings, ctx.workspace_id)
        meta: dict[str, Any] = {"configured": connection["configured"], "connection": connection, "lastSuccessAt": _iso(last_meta_ok),
                                "adCount": len(ads), "totalSpend": None, "liveLeadAds": []}
        if ads:
            meta["totalSpend"] = round(sum(float((a.metrics or {}).get("spend") or 0) for a in ads), 2)
            live = [a for a in ads if (a.status or "").upper() == "ACTIVE" and a.channel == "lead_form"]
            if live:
                since = now - timedelta(hours=24)
                counts: dict[str, dict[str, int]] = {a.ad_id: {"total": 0, "last24h": 0} for a in live}
                for ad_id, created in db.execute(select(AdsLead.ad_id, AdsLead.created_time).where(AdsLead.ad_id.in_(list(counts)))):
                    counts[ad_id]["total"] += 1
                    created_at = _dt(created)
                    if created_at and created_at >= since:
                        counts[ad_id]["last24h"] += 1
                meta["liveLeadAds"] = [{"adId": a.ad_id, "adName": a.ad_name, "campaignName": a.campaign_name,
                                        "firstImpressionDate": a.first_impression_date, "createdTime": a.created_time,
                                        "leads24h": counts[a.ad_id]["last24h"], "leadsTotal": counts[a.ad_id]["total"]} for a in live]
        else:
            notes.append("No Meta ads data in NADIA: spend and zero-lead checks skipped.")

        # Spend observations from this agent's own earlier runs (Meta gives lifetime spend; the difference is the pace).
        history = []
        if self.key and ctx.workspace_id:
            rows = db.execute(select(AgentRun.started_at, AgentRun.context_snapshot["metaAds"]["totalSpend"].astext)
                              .where(AgentRun.agent_key == self.key, AgentRun.status == "succeeded", AgentRun.started_at >= now - timedelta(days=8))
                              .order_by(AgentRun.started_at))
            history = [{"at": _iso(at), "totalSpend": float(total)} for at, total in rows if at is not None and total not in (None, "null")]

        beats = {h.name: h.last_seen_at for h in db.scalars(select(WorkerHeartbeat).where(WorkerHeartbeat.name.in_(("worker", "scheduler"))))}
        heartbeats = {"backgroundConfigured": bool(settings.redis_url), "worker": _iso(beats.get("worker")), "scheduler": _iso(beats.get("scheduler")),
                      "workerStaleAfterSeconds": WORKER_STALE_SECONDS,
                      "schedulerStaleAfterSeconds": settings.instagram_scheduler_tick_seconds * 2 + 60}
        if not settings.redis_url:
            notes.append("Background work (REDIS_URL) is not configured: heartbeat checks skipped.")

        from app.services.credentials.health import expiry_days

        return {"observedAt": now.isoformat(), "tokenExpiryDays": expiry_days(db), "instagram": instagram, "facebookPages": pages, "instagramSyncRuns": ig_runs,
                "adsSyncRuns": ads_runs, "metaAds": meta, "spendHistory": history, "heartbeats": heartbeats, "notes": notes}

    # --------------------------------------------------------------------------------------------------- plan
    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        out: list[ProposedAction] = []

        def explain_unknown(code: Any, detail: Any = None) -> None:
            """The last alert gets an AI request when its error code is not one NADIA knows."""
            text = str(code or "").strip()
            if text and text.lower() not in KNOWN_ERROR_CODES and out:
                out[-1].ai_request = {"reason": f"unknown error code ({text[:60]})", "code": text[:80], "detail": str(detail or "")[:300]}

        def alert(fp: str, title: str, body: str, *, severity: str, fix: str, evidence: list[dict], rationale: str,
                  target: tuple[str, str] | None = None, confidence: float = 0.95, meta: list[dict] | None = None,
                  event_key: str | None = None) -> None:
            href, label = FIX_LINKS[fix]
            extra = {"eventKey": event_key} if event_key else {}  # the core event's key: one notice per member, not two
            out.append(ProposedAction(
                kind="notify", fingerprint=fp, rationale=rationale, evidence=evidence, confidence=confidence, risk="low",
                target_type=target[0] if target else None, target_id=target[1] if target else None,
                payload={"title": title, "body": body, "severity": severity, "category": "account", "href": href, "fixLabel": label,
                         "meta": meta or [{"label": e["label"], "value": str(e["value"])} for e in evidence[:4]], "agentTitle": self.title,
                         **extra},
            ))

        # 1. Instagram tokens, reconnect state and permissions.
        warn_days = snapshot.get("tokenExpiryDays") if isinstance(snapshot.get("tokenExpiryDays"), int) else TOKEN_WARN_DAYS
        for c in snapshot.get("instagram") or []:
            handle = f"@{c.get('username') or c['id']}"
            expires = _dt(c.get("tokenExpiresAt"))
            gen = c.get("credentialGeneration") if isinstance(c.get("credentialGeneration"), int) else None
            src = "instagram_connections"
            if expires and expires <= now:
                alert(f"ig_token_expired:{c['id']}", f"Instagram token expired for {handle}",
                      f"The Instagram access token for {handle} expired on {_ist(expires)}. Syncing has stopped until the account is reconnected.",
                      severity="urgent", fix="instagram", target=("instagram_connection", c["id"]), confidence=0.99,
                      rationale=f"token_expires_at ({_ist(expires)}) is in the past.", event_key=reauth_key("instagram", c["id"], now, gen),
                      evidence=[_ev("Account", handle, src), _ev("Token expired", expires.isoformat(), src), _ev("Status", c.get("status"), src)])
            elif expires and expires <= now + timedelta(days=warn_days):
                days = max(0, round((expires - now).total_seconds() / 86400))
                alert(f"ig_token_expiring:{c['id']}", f"Instagram token for {handle} expires in {days} day(s)",
                      f"The Instagram access token for {handle} expires on {_ist(expires)}. Reconnect the account before then to keep syncing.",
                      severity="high", fix="instagram", target=("instagram_connection", c["id"]), confidence=0.97,
                      rationale=f"token_expires_at ({_ist(expires)}) is within {warn_days} days.",
                      event_key=token_expiring_key("instagram", c["id"], expires, gen),
                      evidence=[_ev("Account", handle, src), _ev("Token expires", expires.isoformat(), src), _ev("Days left", days, src)])
            elif c.get("status") == "needs_reauth":
                alert(f"ig_needs_reauth:{c['id']}", f"Instagram {handle} needs to be reconnected",
                      f"Instagram rejected NADIA's access for {handle} (last error: {c.get('lastErrorCode') or 'not given'}). Reconnect the account.",
                      severity="urgent", fix="instagram", target=("instagram_connection", c["id"]),
                      rationale="The connection status is needs_reauth.", event_key=reauth_key("instagram", c["id"], now, gen),
                      evidence=[_ev("Account", handle, src), _ev("Status", "needs_reauth", src), _ev("Last error", c.get("lastErrorCode") or "—", src)])
                explain_unknown(c.get("lastErrorCode"))
            if c.get("missingScopes"):
                scopes = ", ".join(c["missingScopes"])
                alert(f"ig_missing_scopes:{c['id']}:{scopes}", f"Instagram {handle} is missing permissions",
                      f"{handle} was connected without: {scopes}. Some data cannot be read until the account is reconnected with these permissions.",
                      severity="high", fix="instagram", target=("instagram_connection", c["id"]), confidence=0.9,
                      rationale="Requested permissions are not in granted_scopes.",
                      evidence=[_ev("Account", handle, src), _ev("Missing permissions", scopes, src)])

        # 2. Facebook Pages: expired connection, sync errors, permissions.
        for p in snapshot.get("facebookPages") or []:
            src = "facebook_pages"
            if p.get("status") == "expired":
                alert(f"fb_token_expired:{p['id']}", f"Facebook Page \"{p['name']}\" needs to be reconnected",
                      f"Meta no longer accepts NADIA's Page token for \"{p['name']}\". Reconnect the Page to resume syncing and posting.",
                      severity="urgent", fix="facebook", target=("facebook_page", p["id"]), confidence=0.98,
                      rationale="The Page status is expired (token rejected by Meta).",
                      event_key=reauth_key("facebook", p["id"], now, p.get("credentialGeneration") if isinstance(p.get("credentialGeneration"), int) else None),
                      evidence=[_ev("Page", p["name"], src), _ev("Status", "expired", src), _ev("Last synced", p.get("lastSyncedAt") or "never", src)])
            elif p.get("lastErrorCode"):
                alert(f"fb_sync_failed:{p['id']}", f"Facebook Page sync failed for \"{p['name']}\"",
                      f"The last sync of \"{p['name']}\" failed ({p['lastErrorCode']}). {p.get('lastError') or ''}".strip(),
                      severity="high", fix="facebook", target=("facebook_page", p["id"]),
                      rationale="facebook_pages.last_error_code is set after the last sync.",
                      event_key=sync_failed_key("facebook", p["id"], now),
                      evidence=[_ev("Page", p["name"], src), _ev("Error", p["lastErrorCode"], src), _ev("Last synced", p.get("lastSyncedAt") or "never", src)])
                explain_unknown(p.get("lastErrorCode"), p.get("lastError"))
            if p.get("missingScopes") and p.get("status") != "expired":
                scopes = ", ".join(p["missingScopes"])
                alert(f"fb_missing_scopes:{p['id']}:{scopes}", f"Facebook Page \"{p['name']}\" is missing permissions",
                      f"\"{p['name']}\" was connected without: {scopes}. Reconnect the Page and grant them.",
                      severity="high", fix="facebook", target=("facebook_page", p["id"]), confidence=0.9,
                      rationale="Configured Page permissions are not in granted_scopes.",
                      evidence=[_ev("Page", p["name"], src), _ev("Missing permissions", scopes, src)])

        # 3. Instagram sync runs: failed or stuck (latest run per account).
        handles = {c["id"]: f"@{c.get('username') or c['id']}" for c in snapshot.get("instagram") or []}
        for r in snapshot.get("instagramSyncRuns") or []:
            src, handle = "instagram_sync_runs", handles.get(r["connectionId"], r["connectionId"])
            queued, lease = _dt(r.get("queuedAt")), _dt(r.get("leaseExpiresAt"))
            if r["status"] == "failed":
                alert(f"ig_sync_failed:{r['connectionId']}", f"Instagram sync failed for {handle}",
                      f"The last Instagram sync for {handle} failed ({r.get('errorCategory') or 'no reason recorded'}).",
                      severity="high", fix="instagram", target=("instagram_connection", r["connectionId"]),
                      rationale="The most recent instagram_sync_runs row has status failed.",
                      event_key=sync_failed_key("instagram", r["connectionId"], now),
                      evidence=[_ev("Account", handle, src), _ev("Run", r["id"], src), _ev("Error", r.get("errorCategory") or "—", src),
                                _ev("Finished", r.get("finishedAt") or "—", src)])
                explain_unknown(r.get("errorCategory"))
            elif (r["status"] == "running" and lease and lease < now) or (
                    r["status"] == "queued" and queued and now - queued > timedelta(minutes=IG_STUCK_QUEUED_MINUTES)):
                alert(f"ig_sync_stuck:{r['connectionId']}", f"Instagram sync looks stuck for {handle}",
                      f"An Instagram sync for {handle} has been {r['status']} since {_ist(queued) if queued else 'an unknown time'}. "
                      "Check that the background worker is running.",
                      severity="high", fix="background", target=("instagram_connection", r["connectionId"]), confidence=0.85,
                      rationale="The run's lease expired while running, or it has been queued for over 30 minutes.",
                      evidence=[_ev("Account", handle, src), _ev("Run", r["id"], src), _ev("Status", r["status"], src),
                                _ev("Queued", r.get("queuedAt") or "—", src)])

        # 4. Meta ads sync runs.
        for r in snapshot.get("adsSyncRuns") or []:
            src, label = "ads_sync_runs", "Meta ads" if r["kind"] == "meta" else "Website sign-ups"
            queued, lease = _dt(r.get("queuedAt")), _dt(r.get("leaseExpiresAt"))
            if r["status"] == "failed":
                alert(f"ads_sync_failed:{r['kind']}", f"{label} sync failed",
                      f"The last {label} sync failed ({r.get('errorCode') or 'no reason recorded'}). Numbers on the Ads pages are from the previous successful sync.",
                      severity="high", fix="ads", target=("ads_sync_run", r["id"]),
                      rationale="The most recent ads_sync_runs row has status failed.",
                      event_key=ads_sync_failed_key(r.get("errorCode"), now),
                      evidence=[_ev("Sync", label, src), _ev("Run", r["id"], src), _ev("Error", r.get("errorCode") or "—", src),
                                _ev("Finished", r.get("finishedAt") or "—", src)])
                explain_unknown(r.get("errorCode"))
            elif r["status"] in ("queued", "running") and ((lease and lease < now) or (queued and now - queued > timedelta(minutes=ADS_STUCK_MINUTES))):
                alert(f"ads_sync_stuck:{r['kind']}", f"{label} sync looks stuck",
                      f"A {label} sync has been {r['status']} since {_ist(queued) if queued else 'an unknown time'}. Check the background worker.",
                      severity="high", fix="background", target=("ads_sync_run", r["id"]), confidence=0.85,
                      rationale=f"The run has been active for over {ADS_STUCK_MINUTES} minutes or its lease expired.",
                      evidence=[_ev("Sync", label, src), _ev("Run", r["id"], src), _ev("Status", r["status"], src), _ev("Queued", r.get("queuedAt") or "—", src)])

        meta = snapshot.get("metaAds") or {}
        # 4b. ADS-OAUTH-1: a business connection that can no longer read Ads is never shown as healthy, even with stored data.
        conn = meta.get("connection") or {}
        if conn.get("status") == "needs_attention":
            src = "facebook_business_connections"
            alert(f"ads_connection_attention:{conn.get('accountId') or 'none'}", "Meta Ads connection needs attention",
                  f"NADIA cannot refresh Meta Ads for this workspace: {conn.get('reason') or 'reauthorize the connection'}. "
                  "Numbers on screen are from the last successful sync.",
                  severity="high", fix="ads", confidence=0.95,
                  rationale="The workspace's Facebook business connection cannot read Ads now.",
                  evidence=[_ev("Status", "needs attention", src), _ev("Ad account", conn.get("accountId") or "—", src),
                            _ev("Last successful sync", meta.get("lastSuccessAt") or "—", "ads_sync_runs")])

        # 5. Spend spike (only with 7 days of observations).
        total = meta.get("totalSpend")
        history = [(_dt(h.get("at")), h.get("totalSpend")) for h in snapshot.get("spendHistory") or []]
        history = [(at, float(v)) for at, v in history if at is not None and v is not None]
        if total is not None and history:
            week = [(at, v) for at, v in history if at <= now - timedelta(days=6, hours=12)]
            day = [(at, v) for at, v in history if now - timedelta(hours=27) <= at <= now - timedelta(hours=21)]
            if week and day:
                base_at, base_total = week[-1]
                day_at, day_total = min(day, key=lambda x: abs((now - x[0]) - timedelta(hours=24)))
                days = (now - base_at).total_seconds() / 86400
                last24 = (float(total) - day_total) * (24 * 3600 / max(1.0, (now - day_at).total_seconds()))
                avg = (float(total) - base_total) / days if days > 0 else 0.0
                if avg > 0 and last24 >= 0 and last24 > SPIKE_FACTOR * avg:
                    src = "ads_meta_ads (lifetime spend observed by ops_watchdog runs)"
                    alert(f"ads_spend_spike:{now.astimezone(IST).date().isoformat()}", "Meta ads spend is running hot",
                          f"Spend in the last 24 h is {_money(last24)}, {last24 / avg:.1f}× the 7-day daily average of {_money(avg)}. "
                          "Check budgets and any ad that was changed recently.",
                          severity="high", fix="ads", confidence=0.8,
                          rationale=f"Last-24 h spend is above {SPIKE_FACTOR}× the 7-day average.",
                          evidence=[_ev("Spend, last 24 h", round(last24, 2), src), _ev("7-day daily average", round(avg, 2), src),
                                    _ev("Lifetime spend now", total, src), _ev("Observed since", base_at.isoformat(), src)])

        # 6. Live lead ads with no leads in 24 h (only when the Meta data is fresh).
        last_ok = _dt(meta.get("lastSuccessAt"))
        if last_ok and now - last_ok <= timedelta(hours=ADS_FRESH_HOURS):
            yesterday = (now.astimezone(IST) - timedelta(days=1)).date().isoformat()
            for ad in meta.get("liveLeadAds") or []:
                started = ad.get("firstImpressionDate")
                if ad.get("leads24h") == 0 and started and started <= yesterday:
                    src = "ads_meta_ads + ads_leads"
                    name = ad.get("adName") or ad["adId"]
                    alert(f"ads_zero_leads:{ad['adId']}", f"No leads in 24 h from live ad \"{name}\"",
                          f"\"{name}\" ({ad.get('campaignName') or 'campaign not named'}) is ACTIVE but brought no leads in the last 24 hours. "
                          "Check the lead form, the budget and the audience.",
                          severity="standard", fix="ads", target=("meta_ad", ad["adId"]), confidence=0.75,
                          rationale="Ad status ACTIVE, objective lead form, first impression before yesterday, 0 leads with created_time in the last 24 h.",
                          evidence=[_ev("Ad", name, src), _ev("Leads, last 24 h", 0, src), _ev("Leads, lifetime", ad.get("leadsTotal", 0), src),
                                    _ev("First impression", started, src), _ev("Meta data synced", last_ok.isoformat(), src)])

        # 7. Worker / beat heartbeats.
        beats = snapshot.get("heartbeats") or {}
        if beats.get("backgroundConfigured"):
            for name, label, limit in (("worker", "Background worker", beats.get("workerStaleAfterSeconds") or WORKER_STALE_SECONDS),
                                       ("scheduler", "Scheduler (Celery beat)", beats.get("schedulerStaleAfterSeconds") or 660)):
                seen = _dt(beats.get(name))
                if seen is None or (now - seen).total_seconds() > limit:
                    alert(f"{'worker' if name == 'worker' else 'beat'}_heartbeat_stale", f"{label} is not reporting",
                          f"The {label.lower()} last reported {_ist(seen) if seen else 'never'}. Syncs and agents will not run until it is restarted.",
                          severity="urgent", fix="background", confidence=0.9,
                          rationale=f"worker_heartbeats.{name} is older than {int(limit)} seconds.",
                          evidence=[_ev("Component", label, "worker_heartbeats"), _ev("Last seen", seen.isoformat() if seen else "never", "worker_heartbeats"),
                                    _ev("Stale after (s)", int(limit), "worker_heartbeats")])
        return out

    # -------------------------------------------------------------------------------------------- golden set
    # ------------------------------------------------------------------------------------------ AI fallback
    def ai_assist(self, ai: Any, p: ProposedAction, snapshot: dict[str, Any]) -> None:
        from app.ai.prompts import AGENT_SYSTEMS
        from app.ai.schemas import ErrorExplanation

        req = p.ai_request or {}
        out, model = ai.ask(system=AGENT_SYSTEMS["error"], schema=ErrorExplanation, payload={"code": req["code"], "detail": req.get("detail")})
        if out is None:
            return
        p.ai_model = model
        p.evidence = [*(p.evidence or []), _ev(f"Possible meaning (AI, {model})", out.explanation, "agent ai")]
        p.payload = {**p.payload, "body": f"{p.payload.get('body') or ''}\n\nPossible meaning (AI, may be wrong): {out.explanation}".strip()}

    def golden_cases(self) -> list[dict[str, Any]]:
        now = "2026-12-02T06:00:00+00:00"
        empty = {"observedAt": now, "instagram": [], "facebookPages": [], "instagramSyncRuns": [], "adsSyncRuns": [],
                 "metaAds": {"configured": False, "lastSuccessAt": None, "adCount": 0, "totalSpend": None, "liveLeadAds": []},
                 "spendHistory": [], "heartbeats": {"backgroundConfigured": False}}
        ig = {"id": "igc_eval", "username": "eval", "status": "connected", "tokenExpiresAt": "2026-12-01T00:00:00+00:00", "missingScopes": []}
        history = [{"at": f"2026-11-{day:02d}T06:00:00+00:00", "totalSpend": 1000.0 + (day - 25) * 100} for day in range(25, 31)]
        history.append({"at": "2026-12-01T06:00:00+00:00", "totalSpend": 1600.0})
        return [
            {"name": "no data raises nothing", "input": empty, "expected": {"maxActions": 0}},
            {"name": "expired Instagram token", "input": {**empty, "instagram": [ig]},
             "expected": {"fingerprints": ["ig_token_expired:igc_eval"], "kinds": ["notify"]}},
            {"name": "failed Meta ads sync", "input": {**empty, "adsSyncRuns": [{"id": "adsr_eval", "kind": "meta", "status": "failed",
                                                                                   "queuedAt": now, "errorCode": "token_expired"}]},
             "expected": {"fingerprints": ["ads_sync_failed:meta"]}},
            {"name": "spend spike over 1.5x the 7-day average", "input": {
                **empty, "metaAds": {**empty["metaAds"], "configured": True, "adCount": 3, "totalSpend": 1900.0}, "spendHistory": history},
             "expected": {"fingerprints": ["ads_spend_spike:2026-12-02"]}},
            {"name": "steady spend is not a spike", "input": {
                **empty, "metaAds": {**empty["metaAds"], "configured": True, "adCount": 3, "totalSpend": 1700.0}, "spendHistory": history},
             "expected": {"maxActions": 0}},
        ]
