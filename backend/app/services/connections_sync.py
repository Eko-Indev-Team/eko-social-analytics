"""X-9: one "sync all" for the live connections of the active workspace (the TopBar sync button).

It queues the same background jobs as each connection's own sync route, so nothing new runs against Meta here:

* every Instagram connection that is not disconnected → ``instagram.jobs.enqueue`` (manual trigger, cooldown enforced;
  an already queued or running job is reused, never duplicated);
* every Facebook Page that is usable (connected / action required) → ``facebook.jobs.enqueue`` (a durable job; an
  already queued or running job is reused, never duplicated), only for members who may sync a Page on its own route
  (``facebook:publish``), and not again within a minute of its last sync.

The answer says "queued", never "synced": the numbers change only when the worker finishes.

Nothing is faked. With no live connection the answer says so (``noConnections``); a connection that cannot sync
(needs reconnecting, cooldown, integration not configured) is listed under ``skipped`` with the reason. Sample accounts
from the demonstration dataset are never touched: they are not connections.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError
from app.models import FacebookPage, InstagramConnection
from app.models.enums import IgConnectionStatus
from app.services.common import utcnow

FACEBOOK_SYNCABLE = ("connected", "action_required")


def _iso(value) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


def connections_status(db: Session) -> dict[str, Any]:
    """Live connections of the active workspace (never sample accounts), for honest empty / pending states: whether
    anything is connected, and whether it has synced at least once."""
    from app.services.credentials.health import health_for
    from app.services.facebook.jobs import page_sync_status

    ig_rows = list(db.scalars(select(InstagramConnection).where(InstagramConnection.status != IgConnectionStatus.disconnected)
                              .order_by(InstagramConnection.username)))
    ig_health = health_for(db, "instagram", {c.id: c.credential_generation or 0 for c in ig_rows})
    instagram = [{"platform": "instagram", "id": c.id, "name": f"@{c.username}", "status": str(c.status), "lastSyncedAt": _iso(c.last_synced_at),
                  "lastSyncStatus": c.last_sync_status, "credentialStatus": ig_health[c.id]["status"]} for c in ig_rows]
    pages = list(db.scalars(select(FacebookPage).where(FacebookPage.status != "disconnected").order_by(FacebookPage.name)))
    page_health = health_for(db, "facebook_page", {p.id: p.credential_generation or 0 for p in pages})
    facebook = []
    for p in pages:
        sync = page_sync_status(db, p.id)
        job = sync["active"] or sync["last"]
        facebook.append({"platform": "facebook", "id": p.id, "name": p.name, "status": p.status, "lastSyncedAt": _iso(p.last_synced_at),
                         "lastSyncStatus": job["status"] if job else None, "credentialStatus": page_health[p.id]["status"]})
    items = instagram + facebook
    return {"connections": items, "connected": len(items), "synced": sum(1 for i in items if i["lastSyncedAt"])}


@dataclass
class SyncAllResult:
    queued: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)

    def out(self) -> dict[str, Any]:
        total = len(self.queued) + len(self.skipped)
        return {"queued": self.queued, "skipped": self.skipped, "queuedCount": len(self.queued), "total": total,
                "noConnections": total == 0}


FACEBOOK_SYNC_COOLDOWN = timedelta(seconds=60)  # a Page that synced this recently is not queued again


def sync_all(db: Session, settings: Settings, *, member_id: str | None, dispatcher: Callable[[str, float], Any] | None,
             can_sync_facebook: bool = False) -> SyncAllResult:
    from app.services.facebook import jobs as fb_jobs
    from app.services.instagram import jobs

    result = SyncAllResult()
    pending: list[str] = []
    pending_facebook: list[str] = []

    connections = db.scalars(select(InstagramConnection).where(InstagramConnection.status != IgConnectionStatus.disconnected)
                             .order_by(InstagramConnection.username)).all()
    instagram_ready = settings.instagram_enabled
    for connection in connections:
        item = {"platform": "instagram", "id": connection.id, "name": f"@{connection.username}"}
        if not instagram_ready:
            result.skipped.append({**item, "reason": "integration_not_configured"})
            continue
        if dispatcher is None:
            result.skipped.append({**item, "reason": "background_jobs_unavailable"})
            continue
        try:
            enqueued = jobs.enqueue(db, settings, connection, trigger="manual", member_id=member_id, enforce_cooldown=True)
        except ApiError as exc:
            reason = (exc.details or {}).get("reason") if isinstance(exc.details, dict) else None
            result.skipped.append({**item, "reason": reason or exc.code, "message": str(exc)})
            continue
        if enqueued.created:
            pending.append(enqueued.job.id)
        result.queued.append({**item, "jobId": enqueued.job.id, "deduplicated": not enqueued.created})

    pages = db.scalars(select(FacebookPage).where(FacebookPage.status != "disconnected").order_by(FacebookPage.name)).all()
    facebook_ready = settings.facebook_configured
    for page in pages:
        item = {"platform": "facebook", "id": page.id, "name": page.name}
        if page.status not in FACEBOOK_SYNCABLE:
            result.skipped.append({**item, "reason": "needs_reauth", "message": "This Facebook Page needs to be reconnected."})
        elif not can_sync_facebook:
            result.skipped.append({**item, "reason": "forbidden", "message": "Your role cannot sync Facebook Pages."})
        elif not facebook_ready:
            result.skipped.append({**item, "reason": "integration_not_configured"})
        elif dispatcher is None:
            result.skipped.append({**item, "reason": "background_jobs_unavailable"})
        else:
            active = fb_jobs.active_job(db, page.id)
            if active is None and page.last_synced_at is not None and utcnow() - page.last_synced_at < FACEBOOK_SYNC_COOLDOWN:
                result.skipped.append({**item, "reason": "recently_synced", "message": "This Facebook Page synced less than a minute ago."})
                continue
            try:
                enqueued = fb_jobs.enqueue(db, settings, page, trigger="sync_all", member_id=member_id)
            except ApiError as exc:
                reason = (exc.details or {}).get("reason") if isinstance(exc.details, dict) else None
                result.skipped.append({**item, "reason": reason or exc.code, "message": str(exc)})
                continue
            if enqueued.created:
                pending_facebook.append(enqueued.job.id)
            result.queued.append({**item, "jobId": enqueued.job.id, "status": enqueued.job.status, "deduplicated": not enqueued.created})

    db.commit()  # the job rows exist before any worker can pick them up
    for job_id in pending:
        dispatcher(job_id, 0.0)  # type: ignore[misc]  # pending is only filled when a dispatcher exists
    fb_jobs.dispatch(db, dispatcher, pending_facebook)
    return result
