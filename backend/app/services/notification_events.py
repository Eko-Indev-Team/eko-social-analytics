"""The events NADIA really produces today, as core notifications (P2-2).

Each function is called by the code where the event happens, in that code's session (bound to the record's
workspace). They never raise for notification problems (``notify`` logs and carries on) and put no tokens, raw
provider payloads or contact details in the text: names of connected accounts/Pages and reason codes only.

Event types and recipients
--------------------------
=========================  ==========  ===============================  =========================================
event_type                 category    recipients                       dedupe (one per recipient per …)
=========================  ==========  ===============================  =========================================
connection.reauth_required account     accounts:manage (Owner, Admin)   credential (generation) per IST day
connection.token_expiring  account     accounts:manage                  credential (generation) per expiry date
connection.permission_lost account     accounts:manage                  credential (generation) per missing set
sync.failed                account     accounts:manage                  connection per IST day
ads.sync_failed            campaigns   ads:manage                       error code per IST day
ads.operation_unresolved   campaigns   ads:manage (Owner, Admin)        operation (one notice per unconfirmed change)
publishing.published       content     the post's author (else          post
publishing.failed          content     instagram:publish holders)       post
lead.received              leads       ads:leads                        lead
security.role_changed      security    the member whose role changed    change
security.password_changed  security    the member                       change
=========================  ==========  ===============================  =========================================

Agents (``ops_watchdog``) reporting the same problem use the same key (``reauth_key`` / ``token_expiring_key`` /
``sync_failed_key`` / ``ads_sync_failed_key``), so a member gets one notice whichever side notices first. Credential
keys carry the credential generation: a reconnected (new) credential gets its own notices, the old one's never repeat.

Producers of the credential events: the scheduled revalidation (``app.services.credentials.health``), the sync jobs,
and ``ops_watchdog``. ``platform`` is instagram, facebook (a Page) or facebook_business (the Business Integration /
Meta Ads credential).

Not produced yet (no producer exists; see the tracker): spend / pacing alerts (P2-12), ad rejected, messaging,
webhook backlog, campaign lifecycle.

``ads.operation_unresolved`` (Unit 5): Meta did not confirm an advertising change (publish, activate, pause, resume,
budget, rename); it may or may not have been applied and NADIA will not resend it. Text names only the kind of change.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.services.common import IST, utcnow

from .notifications import Event, NotifyResult, notify

PLATFORM_LABEL = {"instagram": "Instagram account", "facebook": "Facebook Page", "facebook_business": "Facebook business connection"}


def _day(now: datetime) -> str:
    return now.astimezone(IST).strftime("%Y%m%d")


def _gen(generation: int | None) -> str:
    return f"g{generation}:" if generation is not None else ""


def reauth_key(platform: str, connection_id: str, now: datetime, generation: int | None = None) -> str:
    return f"reauth:{platform}:{connection_id}:{_gen(generation)}{_day(now)}"


def token_expiring_key(platform: str, connection_id: str, expires_at: datetime, generation: int | None = None) -> str:
    return f"token-expiring:{platform}:{connection_id}:{_gen(generation)}{_day(expires_at)}"


def permission_lost_key(platform: str, connection_id: str, missing: list[str], generation: int | None = None) -> str:
    return f"permission-lost:{platform}:{connection_id}:{_gen(generation)}{'.'.join(sorted(missing))[:120] or 'unknown'}"


def sync_failed_key(platform: str, connection_id: str, now: datetime) -> str:
    return f"sync-failed:{platform}:{connection_id}:{_day(now)}"


def ads_sync_failed_key(code: str | None, now: datetime) -> str:
    return f"ads-sync-failed:{code or 'unknown'}:{_day(now)}"


def _stamp(now: datetime) -> str:
    return now.strftime("%Y%m%d%H%M%S%f")


def reauth_required(db: Session, *, platform: str, connection_id: str, name: str | None, now: datetime | None = None,
                    generation: int | None = None) -> NotifyResult:
    now = now or utcnow()
    label = PLATFORM_LABEL[platform]
    who = name or label
    return notify(db, Event(
        event_type="connection.reauth_required", key=reauth_key(platform, connection_id, now, generation), category="account", severity="urgent",
        title=f"Reconnect {who}", body=f"NADIA can no longer read {who}: its authorization expired or was revoked. Reconnect it to resume syncing.",
        href="/accounts", action_label="Reconnect", entity_type=f"{platform}_connection", entity_id=connection_id, icon="link_off",
        meta=(("Connection", f"{label}: {who}"),),
    ), permission="accounts:manage", now=now)


def token_expiring(db: Session, *, platform: str, connection_id: str, name: str | None, expires_at: datetime,
                   generation: int | None = None, now: datetime | None = None) -> NotifyResult:
    """The provider reported an expiry within the workspace's ``tokenExpiryDays``. Never sent for an unknown expiry."""
    now = now or utcnow()
    label = PLATFORM_LABEL[platform]
    who = name or label
    days = max(0, int((expires_at - now).total_seconds() // 86400))
    when = expires_at.astimezone(IST).strftime("%d %b %Y")
    return notify(db, Event(
        event_type="connection.token_expiring", key=token_expiring_key(platform, connection_id, expires_at, generation), category="account",
        severity="high", title=f"{who}: authorization expires in {days} day{'s' if days != 1 else ''}",
        body=f"Meta reports that NADIA's authorization for {who} expires on {when} (IST). Reconnect it before then to keep syncing.",
        href="/accounts", action_label="Reconnect", entity_type=f"{platform}_connection", entity_id=connection_id, icon="schedule",
        meta=(("Connection", f"{label}: {who}"), ("Expires", when)),
    ), permission="accounts:manage", now=now)


def permission_lost(db: Session, *, platform: str, connection_id: str, name: str | None, missing: list[str],
                    generation: int | None = None, now: datetime | None = None) -> NotifyResult:
    now = now or utcnow()
    label = PLATFORM_LABEL[platform]
    who = name or label
    return notify(db, Event(
        event_type="connection.permission_lost", key=permission_lost_key(platform, connection_id, missing, generation), category="account",
        severity="urgent", title=f"{who} is missing permissions",
        body=f"Meta no longer grants NADIA every permission it needs for {who}. Reconnect it and allow the requested permissions.",
        href="/accounts", action_label="Reconnect", entity_type=f"{platform}_connection", entity_id=connection_id, icon="key_off",
        meta=(("Connection", f"{label}: {who}"), ("Missing", ", ".join(sorted(missing))[:200] or "unknown")),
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


def ads_operation_unresolved(db: Session, *, workspace_id: str, operation_id: str, operation: str,
                             now: datetime | None = None) -> NotifyResult:
    now = now or utcnow()
    return notify(db, Event(
        event_type="ads.operation_unresolved", key=f"ads-op-unresolved:{operation_id}", category="campaigns", severity="urgent",
        title="Meta did not confirm an ad change",
        body=(f"An advertising change ({operation}) was sent to Meta but not confirmed. It may or may not have been applied, and NADIA "
              "will not resend it. Check it with Meta, or record what Meta Ads Manager shows."),
        href="/ads/studio", action_label="Open Ad Studio", entity_type="ads_operation", entity_id=operation_id, icon="report",
        meta=(("Change", operation),),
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
