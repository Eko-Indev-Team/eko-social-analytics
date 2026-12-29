"""``ops_watchdog`` — NADIA's health check (agent #10 in docs/AGENTS_PLAN.md). L2 by default: it only notifies.

Every 15 minutes it reads NADIA's own tables and raises one ``notify`` action per problem:

* Instagram tokens expiring within the workspace's ``thresholds.tokenExpiryDays`` (default 7) or already expired;
  Facebook Page connections that expired. The scheduled credential revalidation (``app.services.credentials.health``)
  raises the same core events with the same keys (``reauth_key`` / ``token_expiring_key``, both carrying the
  credential generation), so a member gets one notice whichever side notices first;
* failed or stuck syncs (``instagram_sync_runs``, Facebook Page sync errors, Meta ``ads_sync_runs``);
* permissions missing on a connection;
* worker or beat heartbeat stale (only when background work is configured);
* an agent switched off while its data is waiting (for example Meta ads are synced but the Ads watchdog is off), so
  that data is never acted on (moved here from ``follow_through`` on 2026-12-25);
* a job left without its owner (phase 3, 2026-12-25): DMs arriving while the DM Responder is off, drafts a person
  approved waiting while the Ad Launcher is off, posts waiting for captions while the Creative studio is off ("Creative
  studio off while posts wait for captions"), Funnel ROI on while the Goal Keeper (which owns the goal) is off — and
  the DM Responder or Ad Launcher "waiting for Meta permission" (read from their latest run). Weekly, like the above.

Ad spend is not watched here: the spend spike and the zero-lead check moved to ``ads_watchdog`` on 2026-12-25 (one
owner per job, docs/AGENTS_PLAN.md §2b ③). While live ads exist and the Ads watchdog is off, the idle-agent check
above says so.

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

from sqlalchemy import func, select

from app.core.config import FACEBOOK_OPTIONAL_SCOPES, FACEBOOK_REQUIRED_SCOPES, INSTAGRAM_OPTIONAL_SCOPES
from app.models import Agent as AgentRow, AdsMetaAd, AdsSyncRun, FacebookPage, InstagramConnection, InstagramSyncRun, WorkerHeartbeat
from app.models.enums import IgConnectionStatus
from app.services.ads import sync as ads_sync
from app.services.common import IST
from app.services.notification_events import ads_sync_failed_key, reauth_key, sync_failed_key, token_expiring_key

from .base import Agent, AgentContext, ProposedAction
from .knowledge import for_agent

TOKEN_WARN_DAYS = 7
IG_STUCK_QUEUED_MINUTES = 30
ADS_STUCK_MINUTES = 60
WORKER_STALE_SECONDS = 180
# Error codes / categories NADIA itself writes or explains already; anything else may get an AI explanation (when enabled).
KNOWN_ERROR_CODES = frozenset({
    "token_invalid", "token_expired", "permission_missing", "permission_denied", "rate_limited", "timeout", "network_error",
    "connection_unavailable", "connection_disconnected", "worker_lost", "internal_error", "not_configured", "integration_disabled",
    "meta_error", "processing_timeout", "ads_not_configured", "ads_workspace_unresolved", "background_sync_unavailable",
    "facebook_page_not_connected", "image_service_error", "publishing_unavailable", "no_leads", "provider_unavailable", "provider_auth",
    "auth", "unknown", "server_error", "invalid_response", "not_found",
})

# data source → agents that act on it (only the ones that need nothing else to be useful); moved from follow_through.
SOURCE_AGENTS: dict[str, tuple[str, ...]] = {
    "meta_ads": ("ads_watchdog",),
    "instagram": ("engagement_responder", "content_scheduler", "lead_catcher"),
    "facebook_page": ("engagement_responder", "content_scheduler"),
}
SOURCE_NAMES = {"meta_ads": "Meta ads", "instagram": "Instagram", "facebook_page": "the Facebook Page"}

FIX_LINKS = {
    "agents": ("/agents", "Open Agents"),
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
    description = ("Health checks every 15 minutes: expiring tokens, failed or stuck syncs, missing Meta permissions, a stale "
                   "worker or scheduler, and agents switched off while their data is waiting. Alerts in-app and by email with the fix.")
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
    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        """Where each alert sends people to fix the problem (link + button label)."""
        return [{"kind": "playbook", "key": f"fix_link.{name}", "body": {"href": href, "label": label}} for name, (href, label) in FIX_LINKS.items()]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, settings, now = ctx.db, ctx.settings, ctx.now
        notes: list[str] = []

        ig_wanted = set(settings.instagram_requested_scopes) - INSTAGRAM_OPTIONAL_SCOPES  # optional ones are never "missing"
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
            "missingScopes": [s for s in dict.fromkeys(fb_wanted) if s not in set(p.granted_scopes or []) and s not in FACEBOOK_OPTIONAL_SCOPES],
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

        from .sources import check_sources

        # ADS-OAUTH-1: this workspace's own Ads connection (never another workspace's credential, never shown healthy when
        # the business connection cannot read Ads).
        connection = ads_sync.source_state(db, settings, ctx.workspace_id)

        ads = list(db.execute(select(AdsMetaAd.status, AdsMetaAd.channel)))
        live = sum(1 for status, _channel in ads if (status or "").upper() == "ACTIVE")
        if not ads:
            notes.append("No Meta ads data in NADIA (ad spend is the Ads watchdog's job).")
        meta: dict[str, Any] = {"configured": connection["configured"], "connection": connection, "lastSuccessAt": _iso(last_meta_ok),
                                "adCount": len(ads), "liveAds": live}

        # Agents switched off while their data source is connected.
        sources = ctx.sources or check_sources(db, settings, tuple(SOURCE_AGENTS))
        agents = {a.key: {"enabled": bool(a.enabled), "paused": bool(a.paused_reason)} for a in db.scalars(select(AgentRow))}

        beats = {h.name: h.last_seen_at for h in db.scalars(select(WorkerHeartbeat).where(WorkerHeartbeat.name.in_(("worker", "scheduler"))))}
        heartbeats = {"backgroundConfigured": bool(settings.redis_url), "worker": _iso(beats.get("worker")), "scheduler": _iso(beats.get("scheduler")),
                      "workerStaleAfterSeconds": WORKER_STALE_SECONDS,
                      "schedulerStaleAfterSeconds": settings.instagram_scheduler_tick_seconds * 2 + 60}
        if not settings.redis_url:
            notes.append("Background work (REDIS_URL) is not configured: heartbeat checks skipped.")

        handoffs = self._handoffs(ctx, agents)
        from app.services.credentials.health import expiry_days

        return {"observedAt": now.isoformat(), "tokenExpiryDays": expiry_days(db), "instagram": instagram, "facebookPages": pages,
                "instagramSyncRuns": ig_runs, "adsSyncRuns": ads_runs, "metaAds": meta, "heartbeats": heartbeats, "agents": agents,
                "handoffs": handoffs, "sources": {k: {"ok": bool(v.get("ok"))} for k, v in sources.items() if k in SOURCE_AGENTS},
                "notes": notes, "fixLinks": for_agent(ctx, self).bodies("fix_link.")}

    @staticmethod
    def _handoffs(ctx: AgentContext, agents: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """The waiting work of the phase-3 owners, read from published outputs and data rows only (never their settings)."""
        from app.models import AdsStudioDraft, AgentAction, MetaWebhookEvent

        from .outputs import latest_output

        db, now = ctx.db, ctx.now
        dms = db.scalar(select(func.count()).select_from(MetaWebhookEvent).where(
            MetaWebhookEvent.field == "messages", MetaWebhookEvent.object.in_(("instagram", "page")),
            MetaWebhookEvent.received_at >= now - timedelta(days=7))) or 0
        approved = [str((r or {}).get("draftId")) for r in db.scalars(select(AgentAction.result).where(
            AgentAction.agent_key == "campaign_planner", AgentAction.kind == "create_campaign_draft", AgentAction.status == "done",
            AgentAction.decided_by.is_not(None), AgentAction.created_at >= now - timedelta(days=30)))]
        drafts = db.scalar(select(func.count()).select_from(AdsStudioDraft).where(
            AdsStudioDraft.id.in_(approved), AdsStudioDraft.mode != "live")) if approved else 0
        captions = len(latest_output(db, "content_scheduler")[0].get("waitingForCaption") or [])
        waiting = {key: list(latest_output(db, key)[0].get("waitingForPermission") or [])
                   for key in ("dm_responder", "ad_launcher") if (agents.get(key) or {}).get("enabled")}
        return {"dmsLast7Days": int(dms), "approvedDraftsWaiting": int(drafts or 0), "postsWaitingForCaption": captions,
                "waitingForPermission": {k: v for k, v in waiting.items() if v}}

    # --------------------------------------------------------------------------------------------------- plan
    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        now = _dt(snapshot.get("observedAt")) or datetime.now(IST)
        out: list[ProposedAction] = []
        fix_links = snapshot.get("fixLinks") or {}

        def explain_unknown(code: Any, detail: Any = None) -> None:
            """The last alert gets an AI request when its error code is not one NADIA knows."""
            text = str(code or "").strip()
            if text and text.lower() not in KNOWN_ERROR_CODES and out:
                out[-1].ai_request = {"reason": f"unknown error code ({text[:60]})", "code": text[:80], "detail": str(detail or "")[:300]}

        def alert(fp: str, title: str, body: str, *, severity: str, fix: str, evidence: list[dict], rationale: str,
                  target: tuple[str, str] | None = None, confidence: float = 0.95, meta: list[dict] | None = None,
                  event_key: str | None = None) -> None:
            link = fix_links.get(fix) if isinstance(fix_links.get(fix), dict) else {}
            href, label = str(link.get("href") or FIX_LINKS[fix][0]), str(link.get("label") or FIX_LINKS[fix][1])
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

        # 6. Agents switched off while their data is waiting (one alert per agent).
        from .registry import AGENTS

        agents, sources = snapshot.get("agents") or {}, snapshot.get("sources") or {}
        idle: dict[str, list[str]] = {}
        for source, keys in SOURCE_AGENTS.items():
            if not sources.get(source, {}).get("ok"):
                continue
            for key in keys:
                state = agents.get(key)
                if state is not None and not state.get("enabled"):
                    idle.setdefault(key, []).append(SOURCE_NAMES[source])
        live_ads = (snapshot.get("metaAds") or {}).get("liveAds") or 0
        iso = now.astimezone(IST).isocalendar()
        week = f"{iso[0]}-W{iso[1]:02d}"  # an agent left off on purpose is mentioned once a week, not every day
        for key, names in idle.items():
            title = AGENTS[key].title if key in AGENTS else key
            data = " and ".join(names)
            extra = (f" {live_ads} live ad(s) exist, so nobody watches their spend, cost per lead or zero-lead days."
                     if key == "ads_watchdog" and live_ads else "")
            alert(f"agent_idle:{key}:{week}", f"{title} is off while data from {data} is waiting",
                  f"Data from {data} is connected but {title} is switched off, so that data is never acted on.{extra} "
                  "Switch it on in Agents, or disconnect the data if it is not needed.",
                  severity="high" if extra else "standard", fix="agents", target=("agent", key), confidence=0.9,
                  rationale="The data source check passes and the agent that acts on it is disabled.",
                  evidence=[_ev("Agent", title, "agents"), _ev("Data connected", data, "sources"),
                            *([_ev("Live ads", live_ads, "ads_meta_ads")] if key == "ads_watchdog" else [])])

        # 8. Phase 3: a moved job waiting for its new owner, and owners waiting for a Meta permission.
        handoffs = snapshot.get("handoffs") or {}

        def off(key: str) -> bool:
            state = agents.get(key)
            return state is not None and not state.get("enabled")

        gaps = [
            ("dm_responder", handoffs.get("dmsLast7Days") or 0, "direct messages arrived in the last 7 days",
             "Nobody answers Instagram and Messenger DMs (NADIA only keeps them while the DM Responder is on)."),
            ("ad_launcher", handoffs.get("approvedDraftsWaiting") or 0, "campaign draft(s) a person approved wait to be published",
             "Publishing approved drafts to Meta is the Ad Launcher's job; people can still publish from the Ad Studio."),
            ("creative_studio", handoffs.get("postsWaitingForCaption") or 0, "post(s) wait for a caption",
             "The Content scheduler only posts with a caption the Creative studio wrote and a person approved."),
        ]
        for key, count, what, why in gaps:
            if count and off(key):
                title = AGENTS[key].title if key in AGENTS else key
                headline = ("Creative studio off while posts wait for captions" if key == "creative_studio"
                            else f"{title} is off while {count} {what}")
                alert(f"agent_idle:{key}:{week}", headline, f"{count} {what}, but {title} is switched off. {why} Switch it on in Agents.",
                      severity="high", fix="agents", target=("agent", key), confidence=0.9,
                      rationale=f"Since phase 3 (2026-12-25) this job belongs to {title}, which is disabled.",
                      evidence=[_ev("Agent", title, "agents"), _ev("Waiting", count, "data rows / published outputs")])
        goal_readers = [k for k in ("funnel_roi", "campaign_planner") if (agents.get(k) or {}).get("enabled")]
        if off("goal_keeper") and goal_readers:
            names = " and ".join(AGENTS[k].title if k in AGENTS else k for k in goal_readers)
            uses = {"funnel_roi": "Funnel ROI uses its old saved goal", "campaign_planner": "Campaign planner uses its old saved weekly lead target"}
            alert(f"agent_idle:goal_keeper:{week}", f"Goal Keeper is off while {names} {'reads' if len(goal_readers) == 1 else 'read'} its targets",
                  "The revenue goal and the weekly targets belong to the Goal Keeper. While it is off, "
                  + ", ".join(uses[k] for k in goal_readers) + ", and the Reporter's email has no weekly targets. Switch the Goal Keeper on in Agents.",
                  severity="standard", fix="agents", target=("agent", "goal_keeper"), confidence=0.9,
                  rationale=f"{names} {'is' if len(goal_readers) == 1 else 'are'} enabled and read{'s' if len(goal_readers) == 1 else ''} "
                            "the goal or weekly targets from the Goal Keeper's latest run, which is switched off.",
                  evidence=[_ev("Agent", "Goal Keeper", "agents"), *(_ev(AGENTS[k].title if k in AGENTS else k, "enabled", "agents") for k in goal_readers)])
        for key, perms in (handoffs.get("waitingForPermission") or {}).items():
            title = AGENTS[key].title if key in AGENTS else key
            names = ", ".join(perms)
            alert(f"meta_permission:{key}:{week}", f"{title} is waiting for Meta permission {names}",
                  f"{title} is on but cannot act: Meta has not granted {names}. It proposes nothing and never calls Meta until the "
                  "permission is granted (app review / reconnect the account with the permission).",
                  severity="standard", fix="agents", target=("agent", key), confidence=0.9,
                  rationale=f"{title}'s latest run published waitingForPermission.",
                  evidence=[_ev("Agent", title, "agents"), _ev("Missing permission", names, f"{key} latest run")])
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
                 "metaAds": {"configured": False, "lastSuccessAt": None, "adCount": 0, "liveAds": 0},
                 "heartbeats": {"backgroundConfigured": False}}
        ig = {"id": "igc_eval", "username": "eval", "status": "connected", "tokenExpiresAt": "2026-12-01T00:00:00+00:00", "missingScopes": []}
        return [
            {"name": "no data raises nothing", "input": empty, "expected": {"maxActions": 0}},
            {"name": "expired Instagram token", "input": {**empty, "instagram": [ig]},
             "expected": {"fingerprints": ["ig_token_expired:igc_eval"], "kinds": ["notify"]}},
            {"name": "failed Meta ads sync", "input": {**empty, "adsSyncRuns": [{"id": "adsr_eval", "kind": "meta", "status": "failed",
                                                                                   "queuedAt": now, "errorCode": "token_expired"}]},
             "expected": {"fingerprints": ["ads_sync_failed:meta"]}},
            {"name": "ads synced but Ads watchdog off", "input": {
                **empty, "metaAds": {**empty["metaAds"], "configured": True, "adCount": 3, "liveAds": 2},
                "sources": {"meta_ads": {"ok": True}}, "agents": {"ads_watchdog": {"enabled": False}}},
             "expected": {"fingerprints": ["agent_idle:ads_watchdog:2026-W49"], "maxActions": 1}},
            {"name": "posts wait for captions while Creative studio is off", "input": {
                **empty, "agents": {"creative_studio": {"enabled": False}}, "handoffs": {"postsWaitingForCaption": 2}},
             "expected": {"fingerprints": ["agent_idle:creative_studio:2026-W49"], "maxActions": 1}},
            {"name": "DM Responder waiting for Meta permission", "input": {
                **empty, "agents": {"dm_responder": {"enabled": True}}, "handoffs": {"waitingForPermission": {"dm_responder": ["pages_messaging"]}}},
             "expected": {"fingerprints": ["meta_permission:dm_responder:2026-W49"], "maxActions": 1}},
            {"name": "spend is the Ads watchdog's: no spike alert here", "input": {
                **empty, "metaAds": {**empty["metaAds"], "configured": True, "adCount": 3, "liveAds": 2},
                "sources": {"meta_ads": {"ok": True}}, "agents": {"ads_watchdog": {"enabled": True}}},
             "expected": {"maxActions": 0}},
        ]
