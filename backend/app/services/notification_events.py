"""The events NADIA really produces today, as core notifications (P2-2).

Each function is called by the code where the event happens, in that code's session (bound to the record's
workspace). They never raise for notification problems (``notify`` logs and carries on) and put no tokens, raw
provider payloads or contact details in the text: names of connected accounts/Pages and reason codes only.

Event types and recipients
--------------------------
=========================  ==========  ===============================  =========================================
event_type                 category    recipients                       dedupe (one per recipient per …)
=========================  ==========  ===============================  =========================================
connection.reauth_required account     accounts:manage (Owner, Admin)   connection per IST day
sync.failed                account     accounts:manage                  connection per IST day
ads.sync_failed            campaigns   ads:manage                       error code per IST day
publishing.published       content     the post's author (else          post
publishing.failed          content     instagram:publish holders)       post
lead.received              leads       ads:leads                        lead
security.role_changed      security    the member whose role changed    change
security.password_changed  security    the member                       change
=========================  ==========  ===============================  =========================================

Agents (``ops_watchdog``) reporting the same problem use the same key (``reauth_key`` / ``sync_failed_key`` /
``ads_sync_failed_key``), so a member gets one notice whichever side notices first.

Not produced yet (no producer exists; see the tracker): token *expiring* (P1-20), spend / pacing alerts (P2-12),
ad rejected, messaging, webhook backlog, campaign lifecycle.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.services.common import IST, utcnow

from .notifications import Event, NotifyResult, notify

PLATFORM_LABEL = {"instagram": "Instagram account", "facebook": "Facebook Page"}


def _day(now: datetime) -> str:
    return now.astimezone(IST).strftime("%Y%m%d")


def reauth_key(platform: str, connection_id: str, now: datetime) -> str:
    return f"reauth:{platform}:{connection_id}:{_day(now)}"


def sync_failed_key(platform: str, connection_id: str, now: datetime) -> str:
    return f"sync-failed:{platform}:{connection_id}:{_day(now)}"


def ads_sync_failed_key(code: str | None, now: datetime) -> str:
    return f"ads-sync-failed:{code or 'unknown'}:{_day(now)}"


def _stamp(now: datetime) -> str:
    return now.strftime("%Y%m%d%H%M%S%f")


def reauth_required(db: Session, *, platform: str, connection_id: str, name: str | None, now: datetime | None = None) -> NotifyResult:
    now = now or utcnow()
    label = PLATFORM_LABEL[platform]
    who = name or label
    return notify(db, Event(
        event_type="connection.reauth_required", key=reauth_key(platform, connection_id, now), category="account", severity="urgent",
        title=f"Reconnect {who}", body=f"NADIA can no longer read {who}: its authorization expired or was revoked. Reconnect it to resume syncing.",
        href="/accounts", action_label="Reconnect", entity_type=f"{platform}_connection", entity_id=connection_id, icon="link_off",
        meta=(("Connection", f"{label}: {who}"),),
    ), permission="accounts:manage", now=now)


def sync_failed(db: Session, *, platform: str, connection_id: str, name: str | None, reason: str | None,
                now: datetime | None = None) -> NotifyResult:
    now = now or utcnow()
    label = PLATFORM_LABEL[platform]
    who = name or label
    return notify(db, Event(
        event_type="sync.failed", key=sync_failed_key(platform, connection_id, now), category="account", severity="high",
        title=f"Sync failed for {who}", body=f"The latest sync of {who} failed. The data already in NADIA was kept.",
        href="/accounts", action_label="View accounts", entity_type=f"{platform}_connection", entity_id=connection_id, icon="sync_problem",
        meta=(("Connection", f"{label}: {who}"), ("Reason", reason or "unknown")),
    ), permission="accounts:manage", now=now)


def ads_sync_failed(db: Session, *, run_id: str, code: str | None, now: datetime | None = None) -> NotifyResult:
    now = now or utcnow()
    return notify(db, Event(
        event_type="ads.sync_failed", key=ads_sync_failed_key(code, now), category="campaigns", severity="high",
        title="Meta Ads sync failed", body="The latest Meta Ads sync failed. The ads data already in NADIA was kept.",
        href="/ads/overview", action_label="Open Ads", entity_type="ads_sync_run", entity_id=run_id, icon="sync_problem",
        meta=(("Reason", code or "unknown"),),
    ), permission="ads:manage", now=now)


def publish_result(db: Session, *, publication_id: str, status: str, kind: str, account: str, author_member_id: str | None,
                   reason: str | None = None, now: datetime | None = None) -> NotifyResult:
    published = status == "published"
    audience = {"member_ids": [author_member_id]} if author_member_id else {"permission": "instagram:publish"}
    return notify(db, Event(
        event_type="publishing.published" if published else "publishing.failed", key=f"publish:{publication_id}:{status}", category="content",
        severity="standard" if published else "high",
        title=f"{kind.capitalize()} published on {account}" if published else f"{kind.capitalize()} could not be published on {account}",
        body=(f"Your {kind} was published on {account}." if published
              else f"Your {kind} for {account} was not published. Nothing was posted; you can try again."),
        href="/instagram/publish", action_label="Open Publishing", entity_type="instagram_publication", entity_id=publication_id,
        icon="check_circle" if published else "error", meta=(() if published else (("Reason", reason or "unknown"),)),
    ), **audience, now=now)


def lead_received(db: Session, *, lead_id: str, now: datetime | None = None) -> NotifyResult:
    return notify(db, Event(
        event_type="lead.received", key=f"lead:{lead_id}", category="leads", title="New lead from a Meta lead form",
        body="A new lead arrived from your Meta lead form. Open Leads to see it.", href="/ads/leads", action_label="Open leads",
        entity_type="ads_lead", entity_id=lead_id, icon="person_add",
    ), permission="ads:leads", now=now)


def role_changed(db: Session, *, member_id: str, before: str, after: str, now: datetime | None = None) -> NotifyResult:
    now = now or utcnow()
    return notify(db, Event(
        event_type="security.role_changed", key=f"role:{member_id}:{_stamp(now)}", category="security", severity="high",
        title="Your workspace role changed", body=f"Your access in this workspace changed from {before} to {after}.",
        href="/settings", action_label="Open settings", entity_type="team_member", entity_id=member_id, icon="admin_panel_settings",
        meta=(("Before", before), ("After", after)),
    ), member_ids=[member_id], now=now)


def password_changed(db: Session, *, member_id: str, now: datetime | None = None) -> NotifyResult:
    now = now or utcnow()
    return notify(db, Event(
        event_type="security.password_changed", key=f"password:{member_id}:{_stamp(now)}", category="security", severity="high",
        title="Your password was changed", body="Your NADIA password was changed and your other sessions were signed out. "
        "If this was not you, reset your password and tell a workspace admin.",
        href="/settings", action_label="Review security", entity_type="team_member", entity_id=member_id, icon="lock",
    ), member_ids=[member_id], now=now)
