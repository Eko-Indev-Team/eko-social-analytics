"""ADS-OAUTH-3 — automatic lead-form discovery for a workspace's selected Facebook Page.

Before this unit, the Page's Instant Forms were read once, when the Page was selected. Leads were then fetched only for
those forms and only for campaigns whose insights reported leads. A form created at Meta later (outside NADIA), or a form
whose campaign insights were delayed, never had its leads read.

``refresh(...)`` reads ``GET /{page_id}/leadgen_forms`` with the Page token (GET only; nothing is ever sent to Meta).
It runs at the start of every ads sync, when a lead webhook names an unknown form, and from the Admin-only refresh
button. Rules:

- **Append only.** A form NADIA knows is never removed. A form Meta no longer lists gets ``missingSince`` (only after a
  complete read). It still counts toward the stored forms and its stored leads are kept.
- **Bounded pagination.** At most ``MAX_PAGES`` × ``PAGE_SIZE`` forms. A longer list is recorded as ``partial`` /
  ``pagination_incomplete``: what was read is kept and nothing is marked missing.
- **Rate limit and concurrency.** The refresh locks the workspace's business connection row (``SELECT … FOR UPDATE``,
  the same lock as every other credential path). It does not call Meta again when the last attempt is more recent than
  the caller's ``min_interval``: 10 min for webhooks, 1 min for the manual button, none for a sync, which is already
  deduplicated per workspace.
- **Errors are recorded, not raised.** ``forms_sync.error`` is one of ``permission_missing``, ``page_token_unavailable``,
  ``token_expired``, ``meta_error`` or ``pagination_incomplete``. The stored forms are kept.
- **Pending lead webhooks.** When a read finds new forms, the lead webhook events that waited for exactly those forms
  (``lead_form_pending_check``) are queued again. They carry identifiers only (leadgen id, form id, Page id): a lead's
  answers are read from Meta only once its form is known to be on the selected Page.

A demonstration workspace never calls Meta.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import FacebookPage, MetaWebhookEvent
from app.models.facebook_business import FacebookBusinessConnection
from app.services.ads.meta.client import MetaAdsClient, MetaApiError
from app.services.common import utcnow

PAGE_SIZE = 50
MAX_PAGES = 40                      # 2,000 forms per Page; more is reported as partial
WEBHOOK_INTERVAL = timedelta(minutes=10)
MANUAL_INTERVAL = timedelta(minutes=1)
PENDING_CODE = "lead_form_pending_check"
TRIGGERS = ("sync", "webhook", "manual")

ClientFactory = Callable[[Settings], MetaAdsClient]


@dataclass
class FormsRefresh:
    status: str                      # refreshed | throttled | skipped | error
    total: int = 0
    added: list[str] = field(default_factory=list)
    error: str | None = None
    partial: bool = False
    requeued: int = 0


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _parse(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _form_id(value: object) -> str | None:
    text = str(value) if isinstance(value, str | int) and not isinstance(value, bool) else ""
    return text if text.isascii() and text.isdigit() and len(text) <= 32 else None


def known_form_ids(row: FacebookBusinessConnection) -> set[str]:
    return {str(form["id"]) for form in row.forms or [] if form.get("id")}


def page_scopes(row: FacebookBusinessConnection) -> set[str]:
    """Scopes granted for the selected Page (granular scopes limit a permission to the listed assets)."""
    return {s for s in row.scopes or [] if s not in (row.granular_scopes or {}) or row.page_id in row.granular_scopes[s]}


def fetch_page_forms(client: MetaAdsClient, page_id: str) -> tuple[list[dict], bool]:
    """Every form of the Page that Meta lists (cursor pagination), and whether the list was read to its end."""
    rows: list[dict] = []
    params: dict[str, object] = {"fields": "id,name,status", "limit": PAGE_SIZE}
    for _ in range(MAX_PAGES):
        data = client.get(f"{page_id}/leadgen_forms", params)
        rows.extend(r for r in data.get("data") or [] if isinstance(r, dict))
        paging = data.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not paging.get("next") or not after:
            return rows, True
        params = {**params, "after": after}
    return rows, False


def _error_code(exc: MetaApiError) -> str:
    if exc.token_expired:
        return "token_expired"
    if exc.code in (10, 200, 294) or (exc.code is not None and 200 <= exc.code <= 299):
        return "permission_missing"
    return "meta_error"


def _page_client(db: Session, settings: Settings, row: FacebookBusinessConnection,
                 client_factory: ClientFactory | None) -> MetaAdsClient | str:
    """A client reading with the selected Page's token, or an error code."""
    from app.services.facebook import connections as fb_conn
    from app.services.instagram.crypto import TokenCipher

    page = db.scalar(select(FacebookPage).where(FacebookPage.page_id == row.page_id, FacebookPage.status.in_(fb_conn.ACTIVE_STATUSES)))
    if page is None:
        return "page_token_unavailable"
    if "leads_retrieval" not in (page.granted_scopes or []):
        return "permission_missing"
    try:
        token = fb_conn.page_token(TokenCipher.from_settings(settings), page)
    except Exception:  # noqa: BLE001 — missing key, nothing stored or unreadable: reported, never raised
        return "page_token_unavailable"
    page_settings = settings.model_copy(update={"meta_ads_access_token": SecretStr(token),
                                                "meta_ads_api_version": settings.facebook_graph_api_version})
    if client_factory is not None:
        return client_factory(page_settings)
    secret = settings.facebook_app_secret.get_secret_value() if settings.facebook_app_secret else None
    return MetaAdsClient(page_settings, app_secret=secret)


def _record(row: FacebookBusinessConnection, now: datetime, trigger: str, **values: object) -> None:
    state = dict(row.forms_sync or {})
    state.update(attemptedAt=_iso(now), trigger=trigger, **values)
    row.forms_sync = state


def refresh(db: Session, settings: Settings, workspace_id: str, *, trigger: str, min_interval: timedelta = timedelta(0),
            client_factory: ClientFactory | None = None, now: datetime | None = None) -> FormsRefresh:
    """Re-read the selected Page's lead forms (see the module docstring). Does not commit."""
    from app.services.demo_policy import is_demo_workspace
    from app.services.facebook import business

    if trigger not in TRIGGERS:
        raise ValueError(f"unknown trigger {trigger!r}")
    now = now or utcnow()
    row = business.connection(db, workspace_id, lock=True)
    if row is None or not row.page_id or business.status(row) != "connected":
        return FormsRefresh("skipped", total=len(row.forms or []) if row is not None else 0, error="not_connected")
    if is_demo_workspace(db, workspace_id):
        return FormsRefresh("skipped", total=len(row.forms or []), error="demo_workspace")
    state = row.forms_sync or {}
    last = _parse(state.get("attemptedAt"))
    if min_interval and last is not None and now - last < min_interval:
        return FormsRefresh("throttled", total=len(row.forms or []), error=state.get("error"), partial=bool(state.get("partial")))
    if "leads_retrieval" not in page_scopes(row):
        _record(row, now, trigger, error="permission_missing", partial=False, added=0)
        return FormsRefresh("error", total=len(row.forms or []), error="permission_missing")
    client = _page_client(db, settings, row, client_factory)
    if isinstance(client, str):
        _record(row, now, trigger, error=client, partial=False, added=0)
        return FormsRefresh("error", total=len(row.forms or []), error=client)
    try:
        with client:
            listed, complete = fetch_page_forms(client, row.page_id)
    except MetaApiError as exc:
        code = _error_code(exc)
        _record(row, now, trigger, error=code, partial=False, added=0)
        return FormsRefresh("error", total=len(row.forms or []), error=code)

    stamp = _iso(now)
    forms = {str(f["id"]): dict(f) for f in row.forms or [] if f.get("id")}
    seen: set[str] = set()
    added: list[str] = []
    for item in listed:
        form_id = _form_id(item.get("id"))
        if form_id is None:
            continue
        seen.add(form_id)
        name = str(item.get("name") or form_id)[:200]
        status = str(item.get("status") or "")[:32] or None
        if form_id in forms:
            forms[form_id].update(name=name, status=status)
            forms[form_id].pop("missingSince", None)
        else:
            forms[form_id] = {"id": form_id, "name": name, "tasks": [], "status": status, "discoveredAt": stamp, "source": trigger}
            added.append(form_id)
    if complete:
        for form_id, form in forms.items():
            if form_id not in seen and not form.get("missingSince"):
                form["missingSince"] = stamp
    row.forms = list(forms.values())
    _record(row, now, trigger, refreshedAt=stamp, error=None if complete else "pagination_incomplete", partial=not complete,
            added=len(added))
    requeued = requeue_pending(db, row.page_id, added, now) if added else 0
    return FormsRefresh("refreshed", total=len(forms), added=added, error=None if complete else "pagination_incomplete",
                        partial=not complete, requeued=requeued)


def requeue_pending(db: Session, page_id: str, form_ids: list[str], now: datetime) -> int:
    """Lead webhook events of this Page that waited for one of these forms go back to the queue (the beat's
    ``dispatch_due`` sends them within minutes). Finished events of other results are never touched."""
    result = db.execute(
        update(MetaWebhookEvent)
        .where(MetaWebhookEvent.source == "facebook", MetaWebhookEvent.field == "leadgen", MetaWebhookEvent.account_id == page_id,
               MetaWebhookEvent.status.in_(("retrying", "failed")), MetaWebhookEvent.result_code == PENDING_CODE,
               MetaWebhookEvent.payload["form_id"].astext.in_(form_ids))
        .values(status="retrying", attempts=0, next_attempt_at=now, processed_at=None, error_message=None)
        .execution_options(synchronize_session=False))
    return result.rowcount or 0


def status_out(db: Session, row: FacebookBusinessConnection) -> dict:
    """What the Facebook business card shows: form counts, last refresh and lead counts (stored vs attributed to a
    stored ad). Counts only, no lead content."""
    from sqlalchemy import func

    from app.models import AdsLead, AdsMetaAd

    forms = row.forms or []
    state = row.forms_sync or {}
    ids = [str(f["id"]) for f in forms if f.get("id")]
    from app.agents.funnel_roi import normalise_phone

    stored = attributed = verified = insights = 0
    mobiles: set[str] = set()
    without_mobile = 0
    if ids:
        stored = db.scalar(select(func.count()).select_from(AdsLead).where(AdsLead.form_id.in_(ids))) or 0
        attributed = db.scalar(select(func.count()).select_from(AdsLead).where(
            AdsLead.form_id.in_(ids), AdsLead.ad_id.in_(select(AdsMetaAd.ad_id)))) or 0
        # ADS-LEADS-CAP counts, kept apart: Meta's lead object itself named the ad or campaign (never inferred).
        verified = db.scalar(select(func.count()).select_from(AdsLead).where(
            AdsLead.form_id.in_(ids), (AdsLead.meta_ad_id.is_not(None)) | (AdsLead.campaign_attribution == "lead"))) or 0
        for metrics in db.scalars(select(AdsMetaAd.metrics).where(AdsMetaAd.lead_form_id.in_(ids))):
            try:
                insights += int(float((metrics or {}).get("leads") or 0))
            except (TypeError, ValueError):
                pass
        for phone in db.scalars(select(AdsLead.phone).where(AdsLead.form_id.in_(ids))):
            mobile = normalise_phone(phone)
            if mobile:
                mobiles.add(mobile)
            else:
                without_mobile += 1
    pending = db.scalar(select(func.count()).select_from(MetaWebhookEvent).where(
        MetaWebhookEvent.source == "facebook", MetaWebhookEvent.field == "leadgen", MetaWebhookEvent.account_id == row.page_id,
        MetaWebhookEvent.status.in_(("queued", "retrying", "failed")), MetaWebhookEvent.result_code == PENDING_CODE)) or 0 \
        if row.page_id else 0
    return {
        "total": len(forms), "missing": sum(1 for f in forms if f.get("missingSince")),
        "last_refreshed_at": _parse(state.get("refreshedAt")), "last_attempted_at": _parse(state.get("attemptedAt")),
        "last_error": state.get("error"), "partial": bool(state.get("partial")), "last_trigger": state.get("trigger"),
        "stored_leads": stored, "unattributed_leads": stored - attributed, "pending_lead_events": pending,
        "insights_leads": insights, "verified_attributed_leads": verified,
        "unique_people": len(mobiles), "leads_without_mobile": without_mobile,
    }
