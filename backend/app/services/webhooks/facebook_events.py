"""Facebook app webhook handlers (``/webhooks/facebook``; object ``page``, ``permissions``, ``ad_account``).

``page`` / ``leadgen`` — a Lead Ads form was submitted:
    The Page must be authorized in NADIA: either ``META_ADS_PAGE_ID`` or a Facebook Page connected (connected /
    action_required) in the workspace that owns the ads data (``resolve_workspace_id``). A Page id in the payload is never
    enough on its own. The full lead is fetched with the existing Marketing API client (``META_ADS_ACCESS_TOKEN``,
    a System User token with leads_retrieval; else the connected Page's own token) and stored with the existing ads
    lead rules: same ``ads_leads`` row (unique per workspace + Meta lead id, so redeliveries update instead of
    duplicating), same answer labels, contact extraction, PIN code and SBI / ESAF qualification (``requalify``), and a
    staff-set ESAF answer still wins. The scheduled ads sync keeps doing the full reconciliation (ad assignment for shared
    forms, metrics); a webhook never removes anything it stored.

``page`` / ``feed`` — comments and posts on a connected Page:
    comment add / edit → stored in ``facebook_comments`` (Comments Intelligence and the Facebook page read them);
    comment remove → deleted; hide / unhide → flag. A comment on a post NADIA has not synced yet, and post changes,
    ask for a normal Page sync (debounced). Nothing is ever replied to automatically.

``permissions`` / ``ad_account`` — re-check, never act on the payload (X-10). An ad account event names the ad account
selected for a workspace: that workspace's business credential check becomes due now. A permissions event names a
Facebook *user*, whose id is never stored (``intake``), so it cannot be matched to one connection: every connected
business credential's check becomes due instead (a read-only ``debug_token`` call each, in the checker's normal batches).
The scheduled credential check (P1-20) then asks Meta again and marks a connection for reconnection if a permission is
gone. The ad account's own health is never
cached: it is read from Meta before every spending action (``ads/eligibility.py``). An event that matches no connection
is recorded only.
"""

from __future__ import annotations

import secrets
from datetime import timedelta

from pydantic import SecretStr
from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.agents import events as agent_events
from app.core.tenancy import bind_workspace
from app.models import AdsLead, AdsMetaAd, AdsTargetingRecord, FacebookComment, FacebookPage, FacebookPost, MetaWebhookEvent
from app.services.ads import attribution, sync as ads_sync
from app.services.ads.meta.all_ads import AdsFetcher, LEAD_FIELDS, answers_from_field_data, extract_contact, extract_pincode, lead_platform
from app.services.ads.meta.client import MetaAdsClient, MetaApiError
from app.services import notification_events
from app.services.common import utcnow
from app.models.credentials import CredentialHealth
from app.models.facebook_business import FacebookBusinessAsset, FacebookBusinessConnection
from app.services.facebook import business
from app.services.facebook import connections as fb_conn
from app.services.facebook.sync import parse_time, purge_post
from app.services.instagram.crypto import TokenCipher

from . import messaging_events
from .processing import Context, Outcome, PermanentFailure, RetryLater

LEAD_FETCH_FIELDS = f"{LEAD_FIELDS},ad_id,form_id"
RATE_LIMIT_CODES = {4, 17, 32, 613}
PAGE_SYNC_DEBOUNCE = timedelta(seconds=90)
POST_ITEMS = {"post", "status", "photo", "video", "share", "link", "note", "album"}


# ------------------------------------------------------------------------------------- leads
def _active_pages(ctx: Context, page_id: str | None, *, lock: bool = False) -> list[FacebookPage]:
    if not page_id:
        return []
    has_business = select(FacebookBusinessConnection.workspace_id).where(
        FacebookBusinessConnection.workspace_id == FacebookPage.workspace_id).exists()
    selected = select(FacebookBusinessAsset.workspace_id).join(
        FacebookBusinessConnection, FacebookBusinessConnection.workspace_id == FacebookBusinessAsset.workspace_id,
    ).where(FacebookBusinessAsset.workspace_id == FacebookPage.workspace_id,
            FacebookBusinessAsset.asset_type == business.PAGE, FacebookBusinessAsset.asset_id == FacebookPage.page_id,
            FacebookBusinessConnection.status != "disconnected").exists()
    stmt = select(FacebookPage).where(
        FacebookPage.page_id == page_id, FacebookPage.status.in_(fb_conn.ACTIVE_STATUSES),
        or_(~has_business, selected),
    )
    if lock:
        stmt = stmt.order_by(FacebookPage.id).with_for_update().execution_options(populate_existing=True)
    return list(ctx.db.scalars(stmt))


def _lead_client(ctx: Context, page: FacebookPage | None) -> tuple[MetaAdsClient, bool]:
    """(client, uses_page_token). Prefers the System User token; falls back to the connected Page's token."""
    factory = ctx.clients.get("meta_ads")
    settings = ctx.settings
    if settings.meta_ads_configured:
        return (factory(settings) if factory else MetaAdsClient(settings)), False
    if page is not None:
        try:
            cipher = (ctx.clients.get("cipher") or (lambda: TokenCipher.from_settings(settings)))()
            plain = fb_conn.page_token(cipher, page)
        except Exception:  # noqa: BLE001 — missing key, nothing stored or unreadable: a retry cannot fix it
            raise PermanentFailure("token_missing", "The connected Page's token could not be read; reconnect the Page or set META_ADS_ACCESS_TOKEN.") from None
        page_settings = settings.model_copy(update={"meta_ads_access_token": SecretStr(plain),
                                                    "meta_ads_api_version": settings.facebook_graph_api_version})
        secret = settings.facebook_app_secret.get_secret_value() if settings.facebook_app_secret else None
        return (factory(page_settings) if factory else MetaAdsClient(page_settings, app_secret=secret)), True
    raise PermanentFailure("token_missing", "No token can read leads: set META_ADS_ACCESS_TOKEN (System User, leads_retrieval) "
                                            "or connect the Page in NADIA.")


def _raise_for(exc: MetaApiError, page: FacebookPage | None, uses_page_token: bool) -> None:
    if exc.token_expired:
        on_failure = None
        if uses_page_token and page is not None:
            page_id, ciphertext = page.id, page.token_ciphertext

            def expire_used_token(db: Session) -> None:
                current = db.get(FacebookPage, page_id, with_for_update=True, populate_existing=True)
                if current is not None and current.status in fb_conn.ACTIVE_STATUSES and current.token_ciphertext == ciphertext:
                    fb_conn.mark_expired(current)

            on_failure = expire_used_token
        raise PermanentFailure("token_expired", "The Meta token expired or was revoked; reconnect / replace it.",
                               on_failure=on_failure) from None
    if exc.rate_limited or exc.code in RATE_LIMIT_CODES:
        raise RetryLater("rate_limited", str(exc), retry_after=300) from None
    if exc.http_status is None or exc.http_status >= 500 or exc.code in (1, 2):
        raise RetryLater("provider_unavailable", str(exc)) from None
    if exc.code in (10, 200, 294) or (exc.code is not None and 200 <= exc.code <= 299):
        raise PermanentFailure("permission_denied", "The token lacks leads_retrieval / Lead Access for this Page.") from None
    if exc.code == 100:
        raise PermanentFailure("lead_not_readable", "Meta says the lead does not exist or this token cannot read it.") from None
    raise PermanentFailure("meta_error", str(exc)) from None


def _targeted_pincodes(ctx: Context, ad_id: str | None) -> set[str]:
    if not ad_id:
        return set()
    ad = ctx.db.scalar(select(AdsMetaAd).where(AdsMetaAd.ad_id == ad_id))
    if ad is None:
        return set()
    pins = set((ad.targeting or {}).get("targeted_pincodes") or [])
    if not pins and ad.campaign_id:
        record = ctx.db.scalar(select(AdsTargetingRecord).where(AdsTargetingRecord.campaign_id == ad.campaign_id))
        pins = set(record.pincodes or []) if record else set()
    return pins


def _known_form_or_pending(ctx: Context, authorization: FacebookBusinessConnection, page_id: str,
                           form_id: str) -> FacebookBusinessConnection | None:
    """ADS-OAUTH-3: a lead of a form NADIA does not know yet. The selected Page's forms are read again (GET, at most once
    per 10 minutes per workspace). If the form is now listed, the lead is processed. Otherwise the event waits
    (``lead_form_pending_check``, retried with backoff, then kept as failed with that code) and is queued again when a
    later refresh finds the form. Nothing of the lead is read from Meta before its form is known: the event holds only
    identifiers. A lead for a Page other than the selected one never gets here (``page_not_selected``).

    The refresh's outcome is committed at once, so the rate limit holds even when this event is retried. The business
    row is then locked again and re-checked, because a disconnect may have happened in between. Returns the re-locked
    row, or None when the connection no longer authorizes this Page."""
    from app.services.ads import lead_forms

    if page_id != authorization.page_id:
        page = next((p for p in _active_pages(ctx, page_id) if p.workspace_id == authorization.workspace_id), None)
        if page is None or "leads_retrieval" not in (page.granted_scopes or []):
            return None
        try:
            cipher = (ctx.clients.get("cipher") or (lambda: TokenCipher.from_settings(ctx.settings)))()
            token = fb_conn.page_token(cipher, page)
        except Exception:  # noqa: BLE001 — missing or unreadable credential is terminal for this event
            raise PermanentFailure("token_missing", "The connected Page's token could not be read; reconnect the Page.") from None
        page_settings = ctx.settings.model_copy(update={"meta_ads_access_token": SecretStr(token),
                                                        "meta_ads_api_version": ctx.settings.facebook_graph_api_version})
        factory = ctx.clients.get("meta_ads")
        secret = ctx.settings.facebook_app_secret.get_secret_value() if ctx.settings.facebook_app_secret else None
        try:
            with (factory(page_settings) if factory else MetaAdsClient(page_settings, app_secret=secret)) as client:
                forms, complete = lead_forms.fetch_page_forms(client, page_id)
        except MetaApiError as exc:
            _raise_for(exc, page, True)
            raise
        if not complete:
            raise RetryLater(lead_forms.PENDING_CODE, "Meta did not return every form for this Page.", retry_after=300)
        return authorization if form_id in lead_forms.known_form_ids(authorization) or form_id in {str(f.get("id")) for f in forms} else None

    if form_id and form_id in lead_forms.known_form_ids(authorization):
        return authorization
    workspace_id, page_id = authorization.workspace_id, authorization.page_id
    refreshed = lead_forms.refresh(ctx.db, ctx.settings, workspace_id, trigger="webhook", min_interval=lead_forms.WEBHOOK_INTERVAL,
                                   client_factory=ctx.clients.get("meta_ads"))
    ctx.db.commit()
    authorization = business.connection(ctx.db, workspace_id, lock=True)
    selected = ctx.db.scalar(select(FacebookBusinessAsset.asset_id).where(
        FacebookBusinessAsset.workspace_id == workspace_id, FacebookBusinessAsset.asset_type == business.PAGE,
        FacebookBusinessAsset.asset_id == page_id))
    if authorization is None or selected != page_id or business.status(authorization) != "connected" \
            or "leads_retrieval" not in authorization.scopes:
        return None
    if form_id and form_id in lead_forms.known_form_ids(authorization):
        return authorization
    detail = {"throttled": "The Page's forms were read less than 10 minutes ago."}.get(
        refreshed.status, f"The form is not (yet) listed for the selected Page ({refreshed.error or 'read complete'}).")
    raise RetryLater(lead_forms.PENDING_CODE, detail, retry_after=int(lead_forms.WEBHOOK_INTERVAL.total_seconds()))


def handle_leadgen(ctx: Context) -> Outcome:
    value = ctx.event.payload or {}
    leadgen_id = value.get("leadgen_id")
    if not leadgen_id:
        return Outcome("ignored", "malformed_event")
    page_id = value.get("page_id") or ctx.event.account_id
    if page_id != ctx.event.account_id:
        return Outcome("ignored", "page_mismatch")
    authorization = ctx.db.scalar(select(FacebookBusinessConnection).join(
        FacebookBusinessAsset, FacebookBusinessAsset.workspace_id == FacebookBusinessConnection.workspace_id,
    ).where(FacebookBusinessAsset.asset_type == business.PAGE, FacebookBusinessAsset.asset_id == page_id,
            FacebookBusinessConnection.status != "disconnected").with_for_update()) if page_id else None
    if authorization is not None:
        workspace_id = authorization.workspace_id
        if business.status(authorization) != "connected" or "leads_retrieval" not in authorization.scopes:
            return Outcome("ignored", "business_not_authorized", workspace_id)
    else:
        try:
            workspace_id = ads_sync.resolve_workspace_id(ctx.db, ctx.settings)
        except ads_sync.AdsWorkspaceError as exc:
            raise PermanentFailure("ads_workspace_unresolved", exc.message) from None
        if business.connection(ctx.db, workspace_id) is not None:
            return Outcome("ignored", "page_not_selected", workspace_id)
    pages = _active_pages(ctx, page_id)
    own_page = next((p for p in pages if p.workspace_id == workspace_id), None)
    if own_page is None and not (ctx.settings.meta_ads_page_id and ctx.settings.meta_ads_page_id == page_id):
        return Outcome("ignored", "unauthorized_account" if pages else "unknown_account")

    lead_context = ctx
    if authorization is not None:
        if own_page is None or "leads_retrieval" not in own_page.granted_scopes:
            return Outcome("ignored", "lead_access_missing", workspace_id)
        if not str(value.get("form_id") or ""):
            return Outcome("ignored", "form_not_authorized", workspace_id)  # no form named: nothing to wait for
        authorization = _known_form_or_pending(ctx, authorization, page_id, str(value.get("form_id")))
        if authorization is None:
            return Outcome("ignored", "business_not_authorized", workspace_id)
        lead_context = Context(db=ctx.db, event=ctx.event, clients=ctx.clients, dispatcher=ctx.dispatcher,
                               settings=ctx.settings.model_copy(update={"meta_ads_access_token": None}))
    client, uses_page_token = _lead_client(lead_context, own_page)
    try:
        with client:
            # Business path: also Meta's attribution fields (P1-17; the same Page token already reads ad_id here).
            lead = client.get(str(leadgen_id), {"fields": LEAD_FETCH_FIELDS + (",is_organic,campaign_id,adset_id" if authorization is not None else "")})
            if authorization is not None:
                reported_ad = str(lead.get("ad_id") or value.get("ad_id") or "")
                if reported_ad and reported_ad != "0":
                    ads_credential = business.ads_settings(ctx.db, ctx.settings, workspace_id)
                    factory = ctx.clients.get("meta_ads")
                    secret = ctx.settings.facebook_app_secret.get_secret_value() if ctx.settings.facebook_app_secret else None
                    try:
                        with (factory(ads_credential) if factory else MetaAdsClient(ads_credential, app_secret=secret)) as ads_client:
                            ad_metadata = ads_client.get(reported_ad, {"fields": "account_id"})
                    except MetaApiError as exc:
                        _raise_for(exc, None, False)
                        raise
                    if str(ad_metadata.get("account_id") or "").removeprefix("act_") not in business.ad_account_ids(ctx.db, authorization):
                        return Outcome("ignored", "ad_account_not_authorized", workspace_id)
                elif lead.get("is_organic") is not True:
                    return Outcome("ignored", "lead_attribution_unverified", workspace_id)
            form_id = str(lead.get("form_id") or value.get("form_id") or "") or None
            if authorization is not None and form_id != str(value.get("form_id") or ""):
                raise PermanentFailure("form_mismatch", "Meta returned a lead from a different form.")
            questions: dict[str, str] = {}
            if form_id:
                try:
                    questions = AdsFetcher(client).lead_form_questions(form_id)
                except MetaApiError as exc:
                    if exc.token_expired:
                        raise
                    questions = {}  # labels are a nicety: Meta's field names are kept instead
    except business.BusinessAccessError:
        return Outcome("ignored", "business_not_authorized", workspace_id)
    except MetaApiError as exc:
        _raise_for(exc, own_page, uses_page_token)
        raise  # pragma: no cover — _raise_for always raises
    if str(lead.get("id") or leadgen_id) != str(leadgen_id):
        raise PermanentFailure("lead_mismatch", "Meta returned a different lead than the one notified.")

    bind_workspace(ctx.db, workspace_id)
    created = ctx.db.execute(insert(AdsLead).values(workspace_id=workspace_id, meta_lead_id=str(leadgen_id), answers={})
                             .on_conflict_do_nothing(index_elements=["workspace_id", "meta_lead_id"]).returning(AdsLead.id)).scalar() is not None
    row = ctx.db.scalar(select(AdsLead).where(AdsLead.meta_lead_id == str(leadgen_id)).execution_options(populate_existing=True))
    answers = answers_from_field_data(lead.get("field_data"), questions)
    ad_id = str(lead.get("ad_id") or value.get("ad_id") or "") or None
    if ad_id and row.ad_id is None:  # never overrides the shared-form assignment made by the full sync
        row.ad_id = ad_id
    row.form_id = form_id or row.form_id
    row.created_time = str(lead.get("created_time") or row.created_time or "")[:40] or None
    if answers:  # a thinner read never blanks stored answers
        row.answers = answers
        row.name, row.phone = extract_contact(answers)
        row.submitted_pincode = extract_pincode(answers)
    if platform := lead_platform(lead.get("platform")):
        row.platform = platform
    if lead.get("is_organic") is not True:  # organic leads have no ad, campaign or ad set
        ad_campaign = ctx.db.scalar(select(AdsMetaAd.campaign_id).where(AdsMetaAd.ad_id == row.ad_id)) if row.ad_id else None
        attribution.apply(row, lead_campaign_id=lead.get("campaign_id"), lead_adset_id=lead.get("adset_id"), ad_campaign_id=ad_campaign)
    labels = ads_sync.studio_form_labels(ctx.db).get(row.form_id or "")
    ads_sync.requalify(row, _targeted_pincodes(ctx, row.ad_id), ads_sync.markers_for(ctx.settings), labels)
    ctx.db.flush()
    if created:
        agent_events.emit("ads_lead.created", str(leadgen_id), workspace_id=workspace_id, db=ctx.db)
        notification_events.lead_received(ctx.db, lead_id=str(row.id))
    return Outcome("processed", "lead_saved" if created else "lead_updated", workspace_id)


# ------------------------------------------------------------------------------------- feed
def _request_page_sync(ctx: Context, page: FacebookPage) -> str:
    """Ask the existing Page sync to refresh this Page soon (at most once per PAGE_SYNC_DEBOUNCE per Page)."""
    if not ctx.settings.facebook_configured or ctx.dispatcher is None:
        return "sync_on_schedule"  # the hourly scheduled sync will pick the change up
    recent = ctx.db.scalar(select(MetaWebhookEvent.id).where(
        MetaWebhookEvent.source == "facebook", MetaWebhookEvent.account_id == ctx.event.account_id,
        MetaWebhookEvent.result_code == "page_sync_requested", MetaWebhookEvent.processed_at > utcnow() - PAGE_SYNC_DEBOUNCE).limit(1))
    if recent is not None:
        return "page_sync_pending"
    from app.core.errors import ConflictError
    from app.services.demo_policy import DemoWorkspaceRefused
    from app.services.facebook import jobs as fb_jobs

    try:  # a durable job (SYNC-1): a Page with a queued or running sync gets no second one
        result = fb_jobs.enqueue(ctx.db, ctx.settings, page, trigger="webhook", member_id=None)
    except DemoWorkspaceRefused:
        return "demo_workspace"  # the event is recorded; no Meta call is made for a demonstration workspace
    except ConflictError:
        return "connection_needs_reauth"  # no usable stored credential: the event itself is still recorded
    ctx.db.flush()
    if not result.created:
        return "page_sync_pending"
    ctx.after_commit.append((result.job.id, 30.0))  # sent once the job row is committed
    return "page_sync_requested"


def _upsert_comment(ctx: Context, page: FacebookPage, post: FacebookPost, value: dict) -> bool:
    cid = str(value["comment_id"])
    comment = ctx.db.scalar(select(FacebookComment).where(FacebookComment.page_id == page.id, FacebookComment.fb_comment_id == cid))
    created = comment is None
    author = value.get("from") if isinstance(value.get("from"), dict) else {}
    parent_id = value.get("parent_id") if value.get("parent_id") and value.get("parent_id") != value.get("post_id") else None
    if comment is None:
        comment = FacebookComment(id=f"fbcm_{secrets.token_hex(8)}", workspace_id=page.workspace_id, page_id=page.id, post_id=post.id,
                                  fb_comment_id=cid, replied_by_page=False, is_hidden=False, from_page=False)
        ctx.db.add(comment)
    comment.parent_id = parent_id
    if author.get("name"):
        comment.author_name = str(author["name"])[:200]
    comment.from_page = bool(author.get("is_page"))
    if "message" in value:
        comment.message = value.get("message") or None
    comment.created_time = parse_time(value.get("created_time")) or comment.created_time
    if comment.from_page and parent_id:
        parent = ctx.db.scalar(select(FacebookComment).where(FacebookComment.page_id == page.id, FacebookComment.fb_comment_id == parent_id))
        if parent is not None:
            parent.replied_by_page = True
            parent.our_reply_id = parent.our_reply_id or cid
    ctx.db.flush()
    return created and not comment.from_page


def handle_feed(ctx: Context) -> Outcome:
    value = ctx.event.payload or {}
    pages = _active_pages(ctx, ctx.event.account_id, lock=True)
    if not pages:
        return Outcome("ignored", "unknown_account")
    item, verb = str(value.get("item") or ""), str(value.get("verb") or "")
    codes: list[str] = []
    for page in pages:  # Each selected workspace Page receives its own tenant-scoped copy.
        bind_workspace(ctx.db, page.workspace_id)
        if item == "comment":
            cid = value.get("comment_id")
            if not cid:
                return Outcome("ignored", "malformed_event")
            if verb in ("remove", "delete"):
                ctx.db.execute(delete(FacebookComment).where(FacebookComment.page_id == page.id, FacebookComment.fb_comment_id == str(cid)))
                codes.append("comment_removed")
            elif verb in ("hide", "unhide"):
                ctx.db.execute(update(FacebookComment).where(FacebookComment.page_id == page.id, FacebookComment.fb_comment_id == str(cid))
                               .values(is_hidden=verb == "hide").execution_options(synchronize_session=False))
                codes.append("comment_hidden" if verb == "hide" else "comment_unhidden")
            elif verb in ("add", "edit", "edited", "update"):
                post = ctx.db.scalar(select(FacebookPost).where(FacebookPost.page_id == page.id, FacebookPost.fb_post_id == str(value.get("post_id") or "")))
                if post is None:
                    codes.append(_request_page_sync(ctx, page))
                    continue
                if _upsert_comment(ctx, page, post, value):
                    agent_events.emit("facebook_comment.created", str(cid), workspace_id=page.workspace_id, db=ctx.db)
                codes.append("comment_saved")
            else:
                codes.append("unsupported_verb")
        elif item in POST_ITEMS:
            post_id = str(value.get("post_id") or "")
            post = ctx.db.scalar(select(FacebookPost).where(FacebookPost.page_id == page.id, FacebookPost.fb_post_id == post_id)) if post_id else None
            if verb in ("remove", "delete") and post is not None:
                purge_post(ctx.db, post)
                post.status = "deleted"
                codes.append("post_removed")
            else:
                codes.append(_request_page_sync(ctx, page))
        elif item in ("reaction", "like"):
            codes.append("metrics_from_sync")  # counts come from the scheduled sync
        else:
            codes.append("unsupported_item")
    status = "ignored" if all(c in ("unsupported_verb", "unsupported_item", "metrics_from_sync") for c in codes) else "processed"
    return Outcome(status, codes[0], pages[0].workspace_id)


def handle_recorded(ctx: Context) -> Outcome:
    """Permissions / ad account: recorded for the operations view, no action (Page messages: ``handle_page_message``)."""
    return Outcome("processed", "recorded")


def handle_page_message(ctx: Context) -> Outcome:
    """Page messages: the messaging inbox (P1-1, off by default) stores the message when MESSAGING_ENABLED is on; then the
    DM Responder is woken (``processing.saved_direct_message``) from wherever the one copy is (the inbox, or intake's
    ``direct_messages`` copy when the inbox is off). ``dm_saved`` is answered when only the agent's copy kept it."""
    from .processing import saved_direct_message

    outcome = messaging_events.handle_page_message(ctx)
    saved = saved_direct_message(ctx)
    return saved if saved is not None and outcome.status == "ignored" else outcome


def _request_recheck(ctx: Context, rows: list[FacebookBusinessConnection]) -> Outcome:
    if not rows:
        return Outcome("processed", "recorded")
    now = utcnow()
    for row in rows:
        bind_workspace(ctx.db, row.workspace_id)
        ctx.db.execute(update(CredentialHealth).where(CredentialHealth.kind == "facebook_business",
                                                      CredentialHealth.connection_id == row.workspace_id).values(next_check_at=now))
    ctx.db.flush()
    return Outcome("processed", "recheck_requested", rows[0].workspace_id)


def handle_permissions(ctx: Context) -> Outcome:
    rows = list(ctx.db.scalars(select(FacebookBusinessConnection).where(FacebookBusinessConnection.status == "connected")
                               .order_by(FacebookBusinessConnection.workspace_id)))
    return _request_recheck(ctx, rows)


def handle_ad_account(ctx: Context) -> Outcome:
    account = str(ctx.event.account_id or "").removeprefix("act_")
    rows = list(ctx.db.scalars(select(FacebookBusinessConnection).where(FacebookBusinessConnection.ad_account_id == account))) if account else []
    return _request_recheck(ctx, rows)


HANDLERS = {
    ("facebook", "page", "leadgen"): handle_leadgen,
    ("facebook", "page", "feed"): handle_feed,
    ("facebook", "page", "messages"): handle_page_message,
    ("facebook", "permissions", "*"): handle_permissions,
    ("facebook", "ad_account", "*"): handle_ad_account,
}
