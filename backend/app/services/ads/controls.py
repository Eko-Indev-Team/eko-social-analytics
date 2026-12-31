"""Provider-backed advertising controls (Unit 5, P0-1), every one journalled (P0-2), eligibility-checked (P0-3) and
demo-guarded (DEMO-2).

Two phases for every mutation, so the intent is durable before anything is sent:

1. **Prepare** (no locks held across Meta calls): demo check, idempotent replay, local preconditions, compatibility /
   compliance, spending eligibility (live read-only account check), then the operation is recorded ``pending`` and
   **committed**.
2. **Execute**: the credential row is locked first (business ``FOR UPDATE`` / Instagram connection ``FOR SHARE``), then
   the draft, then the operation (lock order credential → draft → operation, everywhere). The operation must still be
   ``pending`` and the credential (kind, generation, ad account) must be the one it was authorized with — otherwise it
   ends ``rejected`` / ``credential_changed`` without a Meta call. Preconditions are re-checked under the locks, then
   the write is sent inside the workspace's provider-write scope, and the outcome is recorded: ``confirmed`` (with the
   objects' statuses read back), ``rejected`` (with the reason), or ``unknown`` (sent, never confirmed: never resent).

A local status is changed only after Meta confirmed it (or a person recorded it): a NADIA campaign linked to a
published ad shows Meta's status, and its own status follows the provider-confirmed one (``sync_campaign_status``).

Duplication creates a **local dry-run draft only** (never a Meta object, never Meta ids); publishing it is a separate,
explicit, authorized action.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from app.core.config import Settings
from app.core.errors import ApiError, ConflictError, NotFoundError, UnprocessableError
from app.models import AdsMetaAd, AdsOperation, AdsStudioDraft, Campaign, InstagramConnection
from app.models.enums import CampaignStatus, IgConnectionStatus
from app.services.audit import record_user_change
from app.services.common import utcnow
from app.services.demo_policy import ensure_provider_writes_allowed, provider_writes

from . import eligibility, operations, write_policy
from .studio import compatibility, formats, special_categories
from .studio.meta import MetaConfig, MetaPublishError, MetaStudioClient

logger = logging.getLogger("nadia.ads.controls")

STATUS_OBJECTS = ("campaign_id", "ad_set_id", "ad_id")


class CredentialMismatch(ConflictError):
    code = "credential_changed"


class ManagedByMeta(ConflictError):
    code = "managed_by_meta"


@dataclass
class Actor:
    member_id: str | None
    name: str | None = None
    initiated_by: str = "member"   # "member" | "agent:<key>"
    agent_action_id: str | None = None


@dataclass
class ControlResult:
    draft: AdsStudioDraft
    operation: AdsOperation | None
    replay: bool = False


# ------------------------------------------------------------------------------------------------ credentials
def credential_snapshot(db: Session, settings: Settings, draft: AdsStudioDraft | None, *, workspace_id: str | None = None,
                        instagram_account_id: str | None = None, ad_account_id: str | None = None) -> dict[str, Any]:
    """Which credential an operation on this draft (or workspace) uses, and its generation. No token, no lock.
    ``ad_account_id`` (P1-24) names the account of a synced ad; whether it is selected is checked by the write policy."""
    from app.services.ads import sync as ads_sync
    from app.services.facebook import business

    ws = draft.workspace_id if draft is not None else workspace_id
    via = ((draft.result or {}).get("publish_via") or {}) if draft is not None else {}
    ig = instagram_account_id or via.get("instagram_account_id")
    if ig:
        conn = db.get(InstagramConnection, ig)
        return {"kind": "instagram", "connection_id": ig, "generation": conn.credential_generation if conn is not None else None,
                "ad_account_id": (via.get("ad_account_id") or "").removeprefix("act_") or None, "workspace_id": ws}
    row = business.connection(db, ws)
    if row is not None:
        # P1-24: the account the draft was published with, else the one chosen for it, else the workspace default.
        published = (via.get("facebook_business") or {}).get("ad_account_id")
        account = (ad_account_id or published or (draft.ad_account_id if draft is not None else None) or row.ad_account_id or "")
        return {"kind": "facebook_business", "generation": row.credential_generation or 0,
                "ad_account_id": account.removeprefix("act_") or None, "workspace_id": ws}
    if settings.meta_ads_access_token is not None and ads_sync.owns_ads(db, settings, ws):
        return {"kind": "server", "generation": None, "workspace_id": ws,
                "ad_account_id": (settings.meta_ads_publish_account_id or "").removeprefix("act_") or None}
    return {"kind": None, "generation": None, "ad_account_id": None, "workspace_id": ws}


def _config(db: Session, settings: Settings, snapshot: dict, *, publish: bool, transport=None) -> MetaConfig:
    from app.services.facebook import business

    from .studio import service as studio

    kind = snapshot.get("kind")
    if kind == "instagram":
        cfg, _ = studio.instagram_meta_config(db, settings, snapshot["connection_id"], ad_account_id=snapshot.get("ad_account_id"),
                                              transport=transport)
        snapshot["ad_account_id"] = cfg.account_id.removeprefix("act_")
        return cfg
    if kind == "facebook_business":
        scoped = business.ads_settings(db, settings, snapshot["workspace_id"], publish=publish, ad_account_id=snapshot.get("ad_account_id"))
        if scoped is None:
            raise studio.StudioNotConfiguredError("The Facebook business connection was removed.")
        cfg = studio.meta_config(scoped)
        cfg.app_secret = settings.facebook_app_secret.get_secret_value() if settings.facebook_app_secret else None
        return cfg
    if kind == "server":
        # The legacy server credential bound to this workspace (META_ADS_WORKSPACE_ID). The Page is required only where a
        # Page is used (publishing: checked by the publish preconditions), not for status changes or reads.
        account = (settings.meta_ads_publish_account_id or "").strip()
        if settings.meta_ads_access_token is None or not account:
            raise studio.StudioNotConfiguredError("The server Meta credential is incomplete: set META_ADS_ACCESS_TOKEN and "
                                                  "META_ADS_PUBLISH_ACCOUNT_ID.", details={"missing": studio.publish_missing(settings)})
        return MetaConfig(token=settings.meta_ads_access_token.get_secret_value(), api_version=settings.meta_ads_api_version,
                          account_id=account, page_id=settings.meta_ads_page_id or "", timeout=settings.meta_ads_http_timeout_seconds)
    raise studio.StudioNotConfiguredError("No Meta advertising credential is connected for this workspace.")


def verify_credential(db: Session, settings: Settings, snapshot: dict, *, publish: bool = True, transport=None) -> MetaConfig:
    return _config(db, settings, snapshot, publish=publish, transport=transport)


def read_client(db: Session, settings: Settings, snapshot: dict, *, transport=None) -> MetaStudioClient:
    """A client that can only read (reconciliation, eligibility). Any write is refused before it is built."""
    return MetaStudioClient(_config(db, settings, snapshot, publish=False, transport=transport), transport=transport, read_only=True)


def read_client_for_operation(db: Session, settings: Settings, op: AdsOperation, draft: AdsStudioDraft | None, *,
                              transport=None) -> MetaStudioClient:
    snapshot = credential_snapshot(db, settings, draft, workspace_id=op.workspace_id)
    if op.credential_kind and snapshot.get("kind") != op.credential_kind:
        raise CredentialMismatch("The workspace now uses a different Meta credential than the one this change was sent with.")
    if op.ad_account_id and snapshot.get("ad_account_id") and str(snapshot["ad_account_id"]) != str(op.ad_account_id):
        raise CredentialMismatch("The workspace's ad account changed since this change was sent.")
    return read_client(db, settings, snapshot, transport=transport)


def _same_credential(op: AdsOperation, fresh: dict) -> bool:
    return (fresh.get("kind") == op.credential_kind and fresh.get("generation") == op.credential_generation
            and (not op.ad_account_id or not fresh.get("ad_account_id") or str(fresh["ad_account_id"]) == str(op.ad_account_id)))


# ------------------------------------------------------------------------------------------------ bookkeeping
def provider_state_record(state: dict, *, source: str) -> dict:
    objects = {k: v for k, v in (state or {}).items() if isinstance(v, dict) and "status" in v}
    return {"objects": objects, "source": source, "read_at": utcnow().isoformat(timespec="seconds")}


def _read_back(client: MetaStudioClient, ids: dict) -> dict:
    """Read each object's configured and effective status after a confirmed write. A failed read is recorded as such:
    the write is still confirmed by Meta's answer, but no status is invented."""
    state: dict[str, dict] = {}
    now = utcnow().isoformat(timespec="seconds")
    from .studio import multi

    for key in (*STATUS_OBJECTS, *(f"ad_id_{p}" for p in multi.EXTRA_POSITIONS)):
        node = ids.get(key)
        if not node:
            continue
        name = key.removesuffix("_id") if key in STATUS_OBJECTS else key.replace("ad_id_", "ad_")  # ad_2 … ad_4: extra ads
        try:
            row = client.read_object(str(node), "id,status,effective_status")
            state[name] = {"id": str(node), "status": row.get("status"), "effective_status": row.get("effective_status"),
                                              "read_at": now}
        except MetaPublishError:
            state[name] = {"id": str(node), "status": None, "effective_status": None, "read_at": now, "read_error": True}
    return state


def sync_campaign_status(db: Session, draft: AdsStudioDraft) -> None:
    """The NADIA campaign linked to a published ad follows the provider-confirmed status (never the other way round)."""
    if not draft.campaign_id or draft.mode != "live":
        return
    campaign = db.get(Campaign, draft.campaign_id)
    if campaign is None or campaign.studio_draft_id != draft.id:
        return
    if draft.status == "active":
        campaign.status = CampaignStatus("active")
    elif draft.status == "built" and (draft.result or {}).get("activated_at"):
        campaign.status = CampaignStatus("paused")


def apply_field_change(draft: AdsStudioDraft, op: AdsOperation) -> None:
    if op.operation == "budget":
        draft.targeting = {**(draft.targeting or {}), "daily_budget": float(op.request["daily_budget"])}
    elif op.operation == "rename":
        draft.result = {**(draft.result or {}), "campaign_name": op.request["name"]}
    elif op.operation == "edit":
        from . import edits

        edits.apply(draft, op)


def apply_manual_resolution(db: Session, draft: AdsStudioDraft, op: AdsOperation, outcome: str) -> None:
    """A person's verified outcome → the draft (evidence kept: ``result.unresolved`` stays, ``manual_resolution`` added)."""
    resolution = {"operation_id": op.id, "outcome": outcome, "by": (op.resolution or {}).get("by"), "at": (op.resolution or {}).get("at"),
                  "statement": (op.resolution or {}).get("statement"), "kind": "human"}
    if op.operation == "publish":
        if outcome == "created_paused":
            from .studio import multi

            # Ads added to an existing ad set never record that campaign / ad set as NADIA-created objects.
            skip = {"image_hash", "campaign_id", "ad_set_id"} if multi.is_existing(draft) else {"image_hash"}
            draft.meta_ids = {**(draft.meta_ids or {}), **{k: v for k, v in (op.provider_ids or {}).items() if k not in skip}}
            draft.status, draft.error = "built", None
        else:
            draft.status = "failed"
            left = [k for k in (op.provider_ids or {}) if k != "image_hash"]
            draft.error = ("A person recorded that the publish did not complete." +
                           (f" Paused objects that may remain in Ads Manager: {', '.join(left)}." if left else "") +
                           " Duplicate the draft to try again.")
    elif op.operation in ("activate", "resume", "pause"):
        target = operations.STATUS_TARGET[op.operation]
        applied = outcome == "applied"
        draft.status = ("active" if target == "ACTIVE" else "built") if applied else (op.request.get("previous_draft_status") or "built")
        draft.error = None
        if applied and target == "ACTIVE" and not (draft.result or {}).get("activated_at"):
            draft.result = {**(draft.result or {}), "activated_at": utcnow().isoformat(timespec="seconds")}
        draft.result = {**(draft.result or {}), "provider_state": {"objects": {}, "source": "person",
                                                                   "read_at": utcnow().isoformat(timespec="seconds")}}
    else:
        if outcome == "applied":
            apply_field_change(draft, op)
        draft.status = op.request.get("previous_draft_status") or "built"
        draft.error = None
    draft.result = {**(draft.result or {}), "manual_resolution": resolution}
    sync_campaign_status(db, draft)


# ------------------------------------------------------------------------------------------------ phases
def _draft(db: Session, draft_id: str, *, lock: bool = False, image: bool = False) -> AdsStudioDraft:
    query = select(AdsStudioDraft).where(AdsStudioDraft.id == draft_id).execution_options(populate_existing=True)
    if image:
        query = query.options(undefer(AdsStudioDraft.image))
    if lock:
        query = query.with_for_update()
    draft = db.scalar(query)
    if draft is None:
        raise NotFoundError("Ad Studio draft", draft_id)
    return draft


def _prepare(db: Session, settings: Settings, draft: AdsStudioDraft, *, operation: str, request: dict, idempotency_key: str | None,
             actor: Actor, precheck: Callable[[AdsStudioDraft], None], eligibility_action: str | None, intent: dict,
             daily_budget: float | None = None, instagram_account_id: str | None = None, transport=None) -> tuple[operations.Begun, dict]:
    ensure_provider_writes_allowed(db, draft.workspace_id, f"ads.{operation}")  # DEMO-2, before anything else
    target = operations.draft_target(draft.id)
    if idempotency_key:
        existing = db.scalar(select(AdsOperation).where(AdsOperation.idempotency_key == idempotency_key.strip()[:128]))
        if existing is not None:
            return operations.Begun(operations._replayed(existing, operations.intent_fingerprint(target, intent)), True), {}
    operations.ensure_no_open(db, target)
    precheck(draft)
    snapshot = credential_snapshot(db, settings, draft, instagram_account_id=instagram_account_id)
    _authorize(db, draft, operation, actor, snapshot)  # Wave 0: one policy check before anything is recorded or read live
    if eligibility_action:
        eligibility.evaluate(db, settings, draft, workspace_id=draft.workspace_id, action=eligibility_action, daily_budget=daily_budget,
                             transport=transport, instagram_account_id=instagram_account_id).raise_if_blocked()
    if eligibility_action in ("activate", "resume", "budget_increase"):
        # Admission is serialized per workspace so concurrent starts / increases cannot together exceed the aggregate limit
        # (the lock is held only for this database work and released by the commit below).
        eligibility.lock_workspace_spending(db, draft.workspace_id)
        _spending_or_raise(db, draft, daily_budget)
    begun = operations.begin(db, workspace_id=draft.workspace_id, operation=operation, target_key=target, draft_id=draft.id,
                             request=request, idempotency_key=idempotency_key, member_id=actor.member_id, initiated_by=actor.initiated_by,
                             agent_action_id=actor.agent_action_id, credential=snapshot, intent=intent)
    if not begun.replay:
        db.commit()  # the intent is durable before anything is sent (a crash from here on leaves it for the lease reaper)
    return begun, snapshot


def _spending_or_raise(db: Session, draft: AdsStudioDraft, daily_budget: float | None) -> None:
    budget = float(daily_budget if daily_budget is not None else (draft.targeting or {}).get("daily_budget") or 0)
    policy = eligibility.spending_policy(db)
    limit = float(policy.max_daily_budget) if policy is not None and policy.max_daily_budget is not None else None
    if limit is None or budget > limit + 0.005:
        raise eligibility.NotEligible("The workspace spending limit does not allow this daily budget.",
                                      details={"limit": limit, "dailyBudget": budget})
    check = eligibility.aggregate_check(db, draft, budget)
    if check.status != eligibility.OK:
        raise eligibility.NotEligible(check.message, details={"check": check.as_dict()})


def _authorize(db: Session, draft: AdsStudioDraft, operation: str, actor: Actor | None, snapshot: dict,
               ad_account_id: str | None = None) -> None:
    """Wave 0 write policy for a draft's Meta objects (read-only mode, credential/account/task, external target, person)."""
    from .studio import multi

    actor = actor or Actor(None)
    # Adding ads to an existing ad set is its own action ("create_ad"), judged by the campaign the ad set is in.
    action = "create_ad" if operation == "publish" and multi.is_existing(draft) else operation
    write_policy.authorize_ad_write(
        db, workspace_id=draft.workspace_id, action=action, target=write_policy.classify(db, draft=draft),
        credential_kind=snapshot.get("kind"), ad_account_id=ad_account_id or snapshot.get("ad_account_id"),
        member_id=actor.member_id, initiated_by=actor.initiated_by)


def _still_authorized(db: Session, actor: Actor, workspace_id: str) -> None:
    """Re-checked right before sending: the member (or the approving member of an agent action, B4) still has
    ``ads:manage`` in this workspace and is active (a role change or suspension after the request was accepted stops it)."""
    write_policy.check_member(db, workspace_id, actor.member_id, actor.initiated_by)


def _abort(db: Session, op: AdsOperation, error_class: str, message: str) -> None:
    """Nothing was sent: a definite outcome, committed before the error is returned."""
    if op.state in ("pending", "in_progress"):
        operations.reject(op, error_class, message, source="nadia")
    db.commit()


def _begin_execute(db: Session, settings: Settings, op_id: str, draft_id: str, acquire: Callable[[AdsStudioDraft], MetaStudioClient],
                   precheck: Callable[[AdsStudioDraft], None], *, instagram_account_id: str | None = None,
                   image: bool = False, actor: Actor | None = None,
                   spend_budget: float | None = None) -> tuple[MetaStudioClient, AdsStudioDraft, AdsOperation]:
    unlocked = _draft(db, draft_id)
    op = operations.get_operation(db, op_id)
    try:
        client = acquire(unlocked)  # locks the credential row first
    except ApiError as exc:
        op = operations.get_operation(db, op_id, lock=True)
        _abort(db, op, "not_sent", exc.message)
        raise
    try:
        draft = _draft(db, draft_id, lock=True, image=image)
        op = operations.get_operation(db, op_id, lock=True)
        if op.state != "pending":
            raise operations._blocked(op)
        fresh = credential_snapshot(db, settings, draft, instagram_account_id=instagram_account_id)
        if not _same_credential(op, fresh):
            _abort(db, op, "credential_changed", "The Meta credential changed after this change was requested; nothing was sent.")
            raise CredentialMismatch("The Meta credential changed after this change was requested (reconnected or replaced). "
                                     "Nothing was sent: try again.")
        try:
            precheck(draft)
            # Execution-time guards: still a live workspace, still authorized, still within the spending policy.
            ensure_provider_writes_allowed(db, draft.workspace_id, f"ads.{op.operation}")
            # B3/B4/B7/B8 again at send time: a setting, role or credential change after approval stops a queued change.
            _authorize(db, draft, op.operation, actor, fresh, ad_account_id=client.cfg.account_id)
            if spend_budget is not None:
                _spending_or_raise(db, draft, spend_budget)
        except ApiError as exc:
            _abort(db, op, "not_sent", exc.message)
            raise
        operations.start(op)
    except BaseException:
        client.close()
        raise
    return client, draft, op


SYSTEM_ACTOR = "system-ads-safety"


def _audit(db: Session, draft: AdsStudioDraft | None, op: AdsOperation, title: str, summary: str, suffix: str | None = None,
           extra: dict | None = None) -> None:
    """Audit every outcome. A signed-in member's request is attributed to them; an agent or background execution
    (worker, retry) is attributed to the system actor with the agent named in the payload. No token, no PII."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models import ActivityActor
    from app.services.audit import record_activity
    from app.services.common import AUTH_KEY

    kind = "Ad Updated" if op.operation != "activate" else "Ad Activated"
    label = ((draft.copy or {}).get("headline") if draft is not None else None) or op.target_key
    payload = {"operationId": op.id, "operation": op.operation, "state": op.state, "draftId": op.draft_id, "metaIds": op.provider_ids,
               "initiatedBy": op.initiated_by, "agentActionId": op.agent_action_id, **(extra or {})}
    if db.info.get(AUTH_KEY) is not None:
        record_user_change(db, category="campaigns", kind=kind, icon="campaign", title=title, summary=summary, target_label=label,
                           target_to="/ads/studio", module="Ads", payload=payload, **({"narrative_suffix": suffix} if suffix else {}))
        return
    db.execute(pg_insert(ActivityActor).values(id=SYSTEM_ACTOR, kind="system", name="Advertising safety", short_label="Ads safety",
                                               icon="campaign", position=55).on_conflict_do_nothing(index_elements=["id"]))
    record_activity(db, channel="agents" if op.initiated_by.startswith("agent:") else None, workspace_id=op.workspace_id,
                    category="campaigns", kind=kind, kind_icon="campaign", kind_tone="neutral", kind_icon_class="text-text-secondary",
                    title=title, summary=summary, narrative=f"{summary} {suffix or ''}".strip(),
                    target={"label": label, "to": "/ads/studio", "module": "Ads"}, actor_id=SYSTEM_ACTOR, payload=payload)


def _meta_error(exc: MetaPublishError):
    from .studio.service import StudioMetaError

    return StudioMetaError(exc.safe_message, details={"tokenExpired": exc.token_expired})


# ------------------------------------------------------------------------------------------------ publish
def publish(db: Session, settings: Settings, draft_id: str, *, instagram_account_id: str | None = None, transport=None,
            idempotency_key: str | None = None, actor: Actor | None = None) -> ControlResult:
    from app.services.ads import sync as ads_sync
    from app.services.facebook import business

    from .studio import existing, multi
    from .studio import publish as publisher
    from .studio import service as studio

    actor = actor or Actor(None)
    draft = _draft(db, draft_id)

    def precheck(d: AdsStudioDraft) -> None:
        if d.mode == "live":
            raise ConflictError("This draft was already published to Meta (paused). Use Activate, or duplicate it to publish a new ad.")
        if d.image_content_type is None and formats.format_of(d.copy) == "image":
            raise UnprocessableError("Add a picture (upload or generate) before publishing to Meta.")
        missing = studio.media_missing(db, d)
        if missing:
            raise UnprocessableError("Finish the ad's media before publishing to Meta: " + " ".join(missing), details={"missing": missing})
        if multi.is_existing(d):
            _existing_compliance(d)
        else:
            _compliance_and_compatibility(settings, d)
        # Configuration is refused before any Meta read or journal entry: no credential at all → everything missing
        # (the pre-Unit 5 contract), then the Page / lead-form privacy link.
        if not instagram_account_id and credential_snapshot(db, settings, d).get("kind") is None:
            missing = studio.publish_missing(settings)
            raise studio.StudioNotConfiguredError("Live publishing is not configured. Add " + ", ".join(missing) + " to backend/.env, or "
                                                  "connect the Facebook business with an ad account.", details={"missing": missing})
        row = business.connection(db, d.workspace_id) if not instagram_account_id else None
        page_id = (row.page_id if row is not None else settings.meta_ads_page_id) or ""
        studio._publish_preconditions(d, settings, page_id=page_id, via_instagram=bool(instagram_account_id))

    request = {"platform": draft.platform, "via": "instagram" if instagram_account_id else "workspace", "ads": multi.ad_count(draft)}
    target = multi.target_of(draft)
    if target is not None:
        if instagram_account_id:
            raise UnprocessableError("Ads for an existing ad set are published with the workspace's Facebook connection.")
        # The existing ad set the new ads go into (reconciliation lists its ads; nothing about it is changed).
        request.update(target_ad_set_id=target["ad_set_id"], target_campaign_id=target["campaign_id"])
    begun, _ = _prepare(db, settings, draft, operation="publish", request=request, idempotency_key=idempotency_key, actor=actor,
                        precheck=precheck, eligibility_action="publish", instagram_account_id=instagram_account_id, transport=transport,
                        intent={"action": "publish", "instagram_account_id": instagram_account_id})
    if begun.replay:
        return ControlResult(_draft(db, draft_id), begun.op, True)
    state: dict[str, Any] = {}

    def acquire(d: AdsStudioDraft) -> MetaStudioClient:
        if instagram_account_id:
            cfg, connection = studio.instagram_meta_config(db, settings, instagram_account_id, transport=transport)
            state.update(connection=connection, settings=settings)
            return MetaStudioClient(cfg, transport=transport)
        scoped = ads_sync.credentials(db, settings, d.workspace_id, lock=True, publish=True, ad_account_id=d.ad_account_id)
        row = business.connection(db, d.workspace_id)
        state.update(connection=None, business=row, settings=scoped)
        if row is not None:
            return studio._business_client(db, scoped, row, transport, lead_form=studio.destination_of(d).get("type") == "lead_form")
        return studio._client(scoped, transport)

    def precheck_locked(d: AdsStudioDraft) -> None:
        precheck(d)
        studio._publish_preconditions(d, state["settings"], page_id=client_holder["client"].cfg.page_id,
                                      via_instagram=state.get("connection") is not None)

    client_holder: dict[str, MetaStudioClient] = {}

    def acquire_and_hold(d: AdsStudioDraft) -> MetaStudioClient:
        client_holder["client"] = acquire(d)
        return client_holder["client"]

    client, draft, op = _begin_execute(db, settings, begun.op.id, draft_id, acquire_and_hold, precheck_locked,
                                       instagram_account_id=instagram_account_id, image=True, actor=actor)
    connection: InstagramConnection | None = state.get("connection")
    facebook_business = state.get("business")
    instagram_user_id = connection.ig_user_id if connection else None
    with client, provider_writes(db, draft.workspace_id, "ads.publish"):
        if facebook_business is not None:
            try:
                instagram_user_id = studio._business_instagram_actor(db, state["settings"], draft, transport)
            except ApiError as exc:
                _abort(db, op, "not_sent", exc.message)
                raise
        studio._rebuild_payload(draft, state["settings"])
        if facebook_business is not None:
            try:
                studio._business_pixel_check(db, state["settings"], draft, transport)
            except business.BusinessAccessError as exc:
                _abort(db, op, "not_sent", str(exc))
                raise
        generation = connection.credential_generation if connection is not None else None
        extra_images = studio.extra_images_of(db, draft)
        try:
            # Videos, thumbnails and carousel pictures go to the ad account first (or are reused from "Preview on Meta"),
            # and new videos must finish Meta's processing: a failure here leaves nothing created on Meta.
            media_refs = _upload_media(db, client, draft, extra_images)
        except MetaPublishError as exc:
            _abort(db, op, "not_sent", exc.safe_message)
            raise _meta_error(exc) from None
        except ApiError as exc:
            _abort(db, op, "not_sent", exc.message)
            raise
        target = multi.target_of(draft)
        if target is not None:
            try:
                existing.verify_unchanged(client, target)  # read live again: same ad set, budget, destination
            except MetaPublishError as exc:
                _abort(db, op, "not_sent", exc.safe_message)
                raise _meta_error(exc) from None
            except ApiError as exc:
                _abort(db, op, "not_sent", exc.message)
                raise
            outcome = publisher.publish_existing(client, draft.payload, image=draft.image, image_content_type=draft.image_content_type,
                                                 ref=op.provider_ref, instagram_user_id=instagram_user_id, extra_images=extra_images,
                                                 media_refs=media_refs)
        else:
            outcome = publisher.publish(client, draft.payload, image=draft.image, image_content_type=draft.image_content_type,
                                        unresolved=draft.targeting.get("unresolved_districts") or [], instagram_user_id=instagram_user_id,
                                        ref=op.provider_ref, extra_images=extra_images, media_refs=media_refs,
                                        states=draft.targeting.get("region_states") or [])
        ad_account = client.account
    op.ad_account_id = op.ad_account_id or ad_account.removeprefix("act_")
    draft.mode = "live"
    draft.meta_ids = outcome.meta_ids
    draft.payload = outcome.sent
    result = {**(draft.result or {}), "published_at": utcnow().isoformat(timespec="seconds"), "token_expired": outcome.token_expired,
              "operation_id": op.id}
    if connection is not None:
        db.refresh(connection, ["credential_generation", "status"])
        if connection.credential_generation != generation or connection.status == IgConnectionStatus.disconnected:
            result["completed_after_revocation"] = True  # the objects exist on Meta (paused); never claimed to be undone (X-5)
        result["publish_via"] = {"instagram_account_id": connection.id, "username": connection.username, "ad_account_id": ad_account}
    if facebook_business is not None:
        form_id = outcome.meta_ids.get("lead_form_id")
        if form_id and form_id not in {form["id"] for form in facebook_business.forms}:
            facebook_business.forms = [*facebook_business.forms, {"id": form_id, "name": "Instant Form", "tasks": []}]
        result["publish_via"] = {"facebook_business": {"business_id": facebook_business.business_id, "page_id": facebook_business.page_id,
                                                       "ad_account_id": ad_account.removeprefix("act_")}, "instagram_actor_id": instagram_user_id}
    draft.result = result
    if outcome.ambiguous:
        op.request = {**op.request, "pending_step": outcome.failed_step}
        operations.mark_unknown(op, "unconfirmed_write", outcome.error or "", provider_ids=outcome.meta_ids)
        operations.mark_draft_unresolved(draft, op, outcome.error or "")
        operations.notify_unresolved(db, op)
    elif outcome.error:
        created = [k for k in outcome.meta_ids if not k.startswith(("image_hash", "video_id"))]
        operations.reject(op, "partial" if created else "provider_rejected", outcome.error, provider_ids=outcome.meta_ids)
        draft.status = "failed"
        left = ", ".join(k.replace("_id", "").replace("_", " ") for k in created)
        draft.error = outcome.error + (f" Already created (paused, no spend) and left in Ads Manager: {left}." if left else "")
    else:
        operations.confirm(op, provider_ids=outcome.meta_ids)
        draft.status, draft.error = "built", None
    _audit(db, draft, op,
           "Ad Studio: publish outcome unconfirmed" if outcome.ambiguous else
           "Ad Studio: published to Meta (paused)" if not outcome.error else "Ad Studio: publish failed",
           f"Ad Studio draft {draft.id}: " + ("Meta did not confirm the last step; NADIA will not resend it." if outcome.ambiguous else
                                              "created paused on Meta." if not outcome.error else "failed to publish."),
           "Created PAUSED on Meta: nothing spends until someone activates it." + (
               f" Added {multi.ad_count(draft)} ad(s) to the existing ad set {target['ad_set_id']}; its campaign, ad set and budget were "
               "not changed." if target is not None else ""),
           extra={"ads": multi.ad_count(draft), "targetAdSetId": (target or {}).get("ad_set_id"), "platform": draft.platform, "via": f"@{connection.username}" if connection else (state.get("business") and "business") or "server"})
    db.flush()
    return ControlResult(draft, op)


def _upload_media(db: Session, client: MetaStudioClient, draft: AdsStudioDraft, extra_images: dict[int, tuple[bytes, str]]) -> dict[str, str]:
    """Upload (or reuse) every video / thumbnail / carousel picture the payload names, and return the refs ("N:slot") plus
    the single pictures "Preview on Meta" already uploaded to this ad account ("N:image"), so they are not sent twice."""
    from .studio import media as media_store

    uploader = media_store.Uploader(db, draft, client.account)
    specs = [draft.payload["ad_creative"]] + [a["ad_creative"] for a in draft.payload.get("ads") or []]
    needed = sorted({p for spec in specs for p in formats.placeholders_in(spec)})
    refs = uploader.all_for(client, needed, single_images={}) if needed else {}
    singles = {**({1: (draft.image, draft.image_content_type)} if draft.image and formats.format_of(draft.copy) == "image" else {}),
               **extra_images}
    for position, (data, _content_type) in singles.items():
        if data and (ref := uploader.known(f"{position}:image", data)) is not None:
            refs[f"{position}:image"] = ref
    return refs


def _compliance_and_compatibility(settings: Settings, draft: AdsStudioDraft) -> None:
    from .studio import service as studio

    lead_form = studio.destination_of(draft).get("type") == "lead_form"
    combo = compatibility.evaluate((draft.brief or {}).get("objective") or "leads", "lead_form" if lead_form else "website",
                                   pixel_configured=bool(settings.meta_ads_pixel_id))
    if combo.status != compatibility.SUPPORTED:
        raise UnsupportedCombination(combo.reason or "This objective and destination combination is not supported.",
                                     details={"compatibility": combo.as_dict()})
    decl = special_categories.declaration_of(draft.brief)
    if decl is None:
        raise ComplianceDecisionRequired(special_categories.D12_NOTE, details={"decision": "D-12", "field": "specialAdCategory"})
    # The payload widens district circles to the category minimum (special_categories.widen_radii); check what is sent.
    sent, _ = special_categories.widen_radii(decl["categories"], (draft.targeting or {}).get("meta_targeting") or {})
    problems = special_categories.violations(decl["categories"], sent)
    if problems:
        raise UnprocessableError(problems[0]["message"], details={"specialAdCategoryViolations": problems})


def _existing_compliance(draft: AdsStudioDraft) -> None:
    """Ads for an existing ad set: the person's special ad category declaration is still required, must match the
    campaign's categories on Meta, and the ad set's live targeting must respect them. Objective and destination are the
    ad set's own (checked by ``existing.fit`` when read and again at send time)."""
    from .studio import existing

    decl = special_categories.declaration_of(draft.brief)
    if decl is None:
        raise ComplianceDecisionRequired(special_categories.D12_NOTE, details={"decision": "D-12", "field": "specialAdCategory"})
    mismatch = existing.category_mismatch(draft)
    if mismatch:
        raise UnprocessableError(mismatch, details={"field": "specialAdCategory", "reason": "category_mismatch"})
    problems = special_categories.violations(decl["categories"], (draft.targeting or {}).get("meta_targeting") or {})
    if problems:
        raise UnprocessableError(problems[0]["message"], details={"specialAdCategoryViolations": problems})


class UnsupportedCombination(UnprocessableError):
    code = "unsupported_combination"


class ComplianceDecisionRequired(ConflictError):
    code = "compliance_decision_required"


# ------------------------------------------------------------------------------------------------ status (activate / pause / resume)
def set_delivery(db: Session, settings: Settings, draft_id: str, *, status: str, confirm_daily_budget: float | None = None, transport=None,
                 idempotency_key: str | None = None, actor: Actor | None = None) -> ControlResult:
    """``status`` ``active`` (activate the first time, resume afterwards) or ``paused``. Activation and resume enable
    spending: they need ``confirm_daily_budget`` equal to the ad's daily budget and full eligibility. Pausing is a safety
    action and needs neither.

    Several ads, one budget: activate / resume set the campaign, the ad set and **every** ad of the draft ACTIVE; a pause
    sets the campaign PAUSED, which stops all its ads. For ads added to an existing ad set only those new ads change (the
    campaign and ad set are never touched), and ``confirm_daily_budget`` is the ad set's shared budget, re-read live first."""
    from .studio import existing, multi
    from .studio import service as studio

    if status not in ("active", "paused"):
        raise UnprocessableError("Status must be active or paused.")
    actor = actor or Actor(None)
    draft = _draft(db, draft_id)
    activated_before = bool((draft.result or {}).get("activated_at"))
    operation = "pause" if status == "paused" else ("resume" if activated_before else "activate")
    budget = float((draft.targeting or {}).get("daily_budget") or 0)

    def precheck(d: AdsStudioDraft) -> None:
        if d.mode != "live":
            raise ConflictError("This is a dry run: nothing exists on Meta yet. Publish it first (paused).")
        if not multi.published_complete(d):
            raise ConflictError("This draft did not finish publishing, so its delivery cannot be changed.")
        if d.status == "unresolved":
            raise operations.OperationUnresolved("Meta has not confirmed an earlier change to this ad. Check with Meta first.")
        if operation == "pause" and d.status != "active":
            raise ConflictError("Only a running ad can be paused.", details={"status": d.status})
        if operation != "pause":
            if d.status == "active":
                raise ConflictError("This ad is already active.")
            if d.status != "built":
                raise ConflictError("This draft cannot be started in its current state.", details={"status": d.status})
            if confirm_daily_budget is None or abs(float(confirm_daily_budget) - budget) > 0.005:
                raise UnprocessableError(f"Confirm the daily budget of ₹{budget:g} to start spending.", details={"dailyBudget": budget})
            _compliance_status_check(d)
            if multi.is_existing(d):
                mismatch = existing.category_mismatch(d)
                if mismatch:
                    raise UnprocessableError(mismatch, details={"field": "specialAdCategory", "reason": "category_mismatch"})

    existing_target = multi.target_of(draft)
    objects = {k: str(draft.meta_ids[k]) for k in multi.status_objects(draft)}
    # A pause of a NADIA campaign pauses the campaign (all its ads stop); new ads in an existing ad set pause one by one.
    target_ids = ({"campaign_id": objects.get("campaign_id")} if operation == "pause" and existing_target is None else objects)
    request = {"status": "PAUSED" if operation == "pause" else "ACTIVE", "previous_status": "ACTIVE" if operation == "pause" else "PAUSED",
               "objects": target_ids, "previous_draft_status": draft.status,
               **({"confirmed_daily_budget": budget} if operation != "pause" else {})}
    begun, _ = _prepare(db, settings, draft, operation=operation, request=request, idempotency_key=idempotency_key, actor=actor,
                        precheck=precheck, eligibility_action=None if operation == "pause" else operation, daily_budget=budget,
                        transport=transport, intent={"action": "delivery", "status": status, "confirm_daily_budget": confirm_daily_budget})
    if begun.replay:
        return ControlResult(_draft(db, draft_id), begun.op, True)
    client, draft, op = _begin_execute(db, settings, begun.op.id, draft_id,
                                       lambda d: studio._client_for(db, settings, d, transport, write=True), precheck, actor=actor,
                                       spend_budget=None if operation == "pause" else budget)
    target = request["status"]
    done: list[str] = []
    with client, provider_writes(db, draft.workspace_id, f"ads.{operation}"):
        if existing_target is not None and operation != "pause":
            try:
                existing.verify_unchanged(client, existing_target)  # the shared budget the person confirmed is still the one on Meta
            except (MetaPublishError, ApiError) as exc:
                message = exc.safe_message if isinstance(exc, MetaPublishError) else exc.message
                operations.reject(op, "not_sent", message, source="nadia")
                db.commit()
                if isinstance(exc, MetaPublishError):
                    raise _meta_error(exc) from None
                raise
        try:
            for key in ("campaign_id", "ad_set_id", *multi.all_ad_keys()):
                if target_ids.get(key):
                    client.set_status(target_ids[key], target)
                    done.append(key)
        except MetaPublishError as exc:
            if exc.ambiguous:
                operations.mark_unknown(op, "unconfirmed_write", exc.safe_message, provider_ids=objects)
                op.provider_state = {**(op.provider_state or {}), "confirmed_before_ambiguity": done}
                operations.mark_draft_unresolved(draft, op, exc.safe_message)
                operations.notify_unresolved(db, op)
                _audit(db, draft, op, "Ad Studio: Meta change unconfirmed",
                       f"Meta did not confirm the {operation} of Ad Studio draft {draft.id}; NADIA will not resend it.",
                       "Use 'Check with Meta', or record what Meta Ads Manager shows.")
                db.flush()
                return ControlResult(draft, op)
            if done:
                # Some objects changed before Meta refused the next one: definite, partial, reported per object.
                state = _read_back(client, objects)
                operations.reject(op, "partial", exc.safe_message, provider_ids=objects, provider_state=state)
                draft.result = {**(draft.result or {}), "provider_state": provider_state_record(state, source="read_back")}
            else:
                operations.reject(op, "token_invalid" if exc.token_expired else "provider_rejected", exc.safe_message, provider_ids=objects)
            draft.error = exc.safe_message
            _audit(db, draft, op, f"Ad Studio: {operation} refused by Meta", f"Meta refused the {operation} of Ad Studio draft {draft.id}.")
            db.commit()
            raise _meta_error(exc) from None
        state = _read_back(client, objects)
    operations.confirm(op, provider_ids=objects, provider_state=state)
    draft.status = "active" if target == "ACTIVE" else "built"
    draft.error = None
    result = {**(draft.result or {}), "provider_state": provider_state_record(state, source="read_back"), "operation_id": op.id}
    if target == "ACTIVE":
        result["activated_at" if not activated_before else "resumed_at"] = utcnow().isoformat(timespec="seconds")
    else:
        result["paused_at"] = utcnow().isoformat(timespec="seconds")
    draft.result = result
    sync_campaign_status(db, draft)
    verb = {"activate": "activated", "resume": "resumed", "pause": "paused"}[operation]
    _audit(db, draft, op, f"Ad Studio: ad {verb} on Meta",
           f"Ad Studio draft {draft.id} {verb} on Meta" + (f" with a daily budget of ₹{budget:g}." if target == "ACTIVE" else "."),
           (f"The {len(target_ids)} new ad(s) in the existing ad set were set to {target} on Meta; the campaign and ad set were not "
            "changed." if existing_target is not None else
            f"Campaign, ad set and {multi.ad_count(draft)} ad(s) were set to ACTIVE on Meta and can now spend." if target == "ACTIVE" else
            "The campaign was set to PAUSED on Meta: it stops spending."), extra={"dailyBudget": budget if target == "ACTIVE" else None})
    db.flush()
    return ControlResult(draft, op)


def _compliance_status_check(draft: AdsStudioDraft) -> None:
    decl = special_categories.declaration_of(draft.brief)
    if decl is None:
        raise ComplianceDecisionRequired(special_categories.D12_NOTE, details={"decision": "D-12", "field": "specialAdCategory"})


# ------------------------------------------------------------------------------------------------ budget / rename
def change_field(db: Session, settings: Settings, draft_id: str, *, name: str | None = None, daily_budget: float | None = None,
                 transport=None, idempotency_key: str | None = None, actor: Actor | None = None,
                 confirm_daily_budget: float | None = None) -> ControlResult:
    from .studio import service as studio

    if (name is None) == (daily_budget is None):
        raise UnprocessableError("Submit one campaign change at a time.")
    actor = actor or Actor(None)
    draft = _draft(db, draft_id)
    operation = "rename" if name is not None else "budget"
    current = float((draft.targeting or {}).get("daily_budget") or 0)
    increase = daily_budget is not None and daily_budget > current + 0.005

    def precheck(d: AdsStudioDraft) -> None:
        from .studio import multi

        if multi.is_existing(d):
            raise ConflictError("These ads were added to an existing ad set. NADIA never changes that campaign or ad set: change its "
                                "budget or name in Ads Manager.", details={"reason": "existing_ad_set"})
        if d.mode != "live" or d.status not in ("built", "active") or not all((d.meta_ids or {}).get(k) for k in STATUS_OBJECTS):
            raise ConflictError("Only an ad that finished publishing can be edited here.", details={"status": d.status})
        if daily_budget is not None:
            if (d.targeting or {}).get("budget_type") == "lifetime":
                # P1-8: the ad set has a lifetime budget; sending a daily budget would change its budget type on Meta.
                raise ConflictError("This ad has a lifetime budget. Change it in Ads Manager; NADIA edits only daily budgets.",
                                    details={"budgetType": "lifetime"})
            if daily_budget <= 0:
                raise UnprocessableError("The daily budget must be above ₹0.")
            if float((d.guardrails or {}).get("max_daily_spend") or 0) < daily_budget:
                raise UnprocessableError("The budget exceeds this draft's daily spend guardrail.")
            if increase and (confirm_daily_budget is None or abs(float(confirm_daily_budget) - daily_budget) > 0.005):
                # P1-6 (AC-P1-6b): an increase can raise spending, so the caller repeats the new amount, as for a start or resume.
                raise UnprocessableError(f"Confirm the new daily budget of ₹{daily_budget:g} to raise it.",
                                         details={"dailyBudget": daily_budget, "previousDailyBudget": current})
        if name is not None and not name.strip():
            raise UnprocessableError("The campaign name cannot be empty.")

    if operation == "budget":
        # P1-8: with campaign budget optimisation the daily budget lives on the campaign, not the ad set.
        budget_object = "campaign_id" if (draft.targeting or {}).get("budget_level") == "campaign" else "ad_set_id"
        request = {"daily_budget": round(float(daily_budget), 2), "previous_daily_budget": current,  # type: ignore[arg-type]
                   "object_id": str(draft.meta_ids.get(budget_object)), "budget_level": budget_object.removesuffix("_id"),
                   "previous_draft_status": draft.status}
    else:
        request = {"name": name.strip()[:400], "previous_name": (draft.result or {}).get("campaign_name") or (draft.payload or {}).get("campaign", {}).get("name"),  # type: ignore[union-attr]
                   "object_id": str(draft.meta_ids.get("campaign_id")), "previous_draft_status": draft.status}
    begun, _ = _prepare(db, settings, draft, operation=operation, request=request, idempotency_key=idempotency_key, actor=actor,
                        precheck=precheck, eligibility_action="budget_increase" if increase and draft.status == "active" else None,
                        daily_budget=daily_budget, transport=transport, intent={"action": operation, "name": name, "daily_budget": daily_budget})
    if begun.replay:
        return ControlResult(_draft(db, draft_id), begun.op, True)
    client, draft, op = _begin_execute(db, settings, begun.op.id, draft_id,
                                       lambda d: studio._client_for(db, settings, d, transport, write=True), precheck, actor=actor,
                                       spend_budget=daily_budget if increase and draft.status == "active" else None)
    with client, provider_writes(db, draft.workspace_id, f"ads.{operation}"):
        try:
            if operation == "budget":
                if client.account_currency() != "INR":
                    _abort(db, op, "not_sent", "NADIA supports budget changes only for INR ad accounts.")
                    raise UnprocessableError("NADIA supports budget changes only for INR ad accounts.")
                client.update_object(request["object_id"], {"daily_budget": round(float(daily_budget) * 100)})  # type: ignore[arg-type]
            else:
                client.update_object(request["object_id"], {"name": request["name"]})
        except MetaPublishError as exc:
            if exc.ambiguous:
                operations.mark_unknown(op, "unconfirmed_write", exc.safe_message, provider_ids={"object_id": request["object_id"]})
                operations.mark_draft_unresolved(draft, op, exc.safe_message)
                operations.notify_unresolved(db, op)
                _audit(db, draft, op, "Ad Studio: Meta change unconfirmed",
                       f"Meta did not confirm the {operation} of Ad Studio draft {draft.id}; NADIA will not resend it.")
                db.flush()
                return ControlResult(draft, op)
            operations.reject(op, "provider_rejected", exc.safe_message)
            _audit(db, draft, op, f"Ad Studio: {operation} refused by Meta", f"Meta refused the {operation} of Ad Studio draft {draft.id}.")
            db.commit()
            raise _meta_error(exc) from None
    operations.confirm(op)
    apply_field_change(draft, op)
    draft.error = None
    _audit(db, draft, op, "Ad Studio: Meta campaign updated", f"Updated Meta draft {draft.id} ({operation}).",
           extra={"dailyBudget": daily_budget, "name": name})
    db.flush()
    return ControlResult(draft, op)


# ------------------------------------------------------------------------------------------------ synced ads (agents)
def _owned_synced_ad(db: Session, ad_id: str) -> AdsMetaAd:
    row = db.scalar(select(AdsMetaAd).where(AdsMetaAd.ad_id == ad_id))
    if row is None:
        raise NotFoundError("Meta ad of this workspace", ad_id)
    return row


def pause_synced_ad(db: Session, settings: Settings, workspace_id: str, ad_id: str, *, transport=None, idempotency_key: str | None = None,
                    actor: Actor | None = None) -> AdsOperation:
    """Pause one Meta ad the workspace's own sync found under its authorized ad account (a safety action: no spending
    check). Journalled like every other mutation; the workspace credential only (never another workspace's).

    B2/B3: an ad no NADIA operation created is *external* (made in Ads Manager): it is paused only when the workspace's
    ``external_ads_control`` is ``pause_only`` or ``full``, checked here and again right before sending."""
    from app.services.ads import sync as ads_sync

    actor = actor or Actor(None)
    ensure_provider_writes_allowed(db, workspace_id, "ads.pause")
    row = _owned_synced_ad(db, ad_id)
    account = (row.account_id or "").removeprefix("act_")
    snapshot = credential_snapshot(db, settings, None, workspace_id=workspace_id, ad_account_id=account or None)
    if snapshot.get("kind") not in ("facebook_business", "server"):
        raise ConflictError("No Meta advertising credential is connected for this workspace.")
    if not account or not snapshot.get("ad_account_id") or account != str(snapshot["ad_account_id"]).removeprefix("act_"):
        raise ConflictError("This ad does not belong to the workspace's selected ad account, so NADIA will not change it.")
    owner_draft = draft_for_meta_object(db, campaign_id=row.campaign_id) or draft_for_meta_object(db, ad_id=ad_id)
    kind = write_policy.classify(db, draft=owner_draft) if owner_draft is not None else "external"

    def authorize() -> None:
        write_policy.authorize_ad_write(db, workspace_id=workspace_id, action="pause", target=kind,
                                        credential_kind=snapshot.get("kind"), ad_account_id=account, member_id=actor.member_id,
                                        initiated_by=actor.initiated_by)

    authorize()
    target = canonical_target(db, campaign_id=row.campaign_id, ad_id=ad_id)
    request = {"status": "PAUSED", "previous_status": "ACTIVE", "objects": {"ad_id": ad_id}, "target": kind}
    begun = operations.begin(db, workspace_id=workspace_id, operation="pause", target_key=target,
                             draft_id=owner_draft.id if owner_draft is not None else None, request=request,
                             idempotency_key=idempotency_key, member_id=actor.member_id, initiated_by=actor.initiated_by,
                             agent_action_id=actor.agent_action_id, credential=snapshot, intent={"action": "pause_synced", "ad_id": ad_id})
    if begun.replay:
        return begun.op
    db.commit()
    ads_sync.credentials(db, settings, workspace_id, lock=True, publish=True)  # locks the business row first (lock order)
    op = operations.get_operation(db, begun.op.id, lock=True)
    if op.state != "pending":
        raise operations._blocked(op)
    if not _same_credential(op, credential_snapshot(db, settings, None, workspace_id=workspace_id, ad_account_id=account)):
        _abort(db, op, "credential_changed", "The Meta credential changed; nothing was sent.")
        raise CredentialMismatch("The Meta credential changed after this change was requested. Nothing was sent.")
    try:
        cfg = _config(db, settings, snapshot, publish=True, transport=transport)
        ensure_provider_writes_allowed(db, workspace_id, "ads.pause")  # execution-time guards (as for drafts)
        authorize()  # B3/B4/B7/B8 again at send time
    except ApiError as exc:
        _abort(db, op, "not_sent", exc.message)
        raise
    operations.start(op)
    with MetaStudioClient(cfg, transport=transport) as client, provider_writes(db, workspace_id, "ads.pause"):
        try:
            client.set_status(ad_id, "PAUSED")
        except MetaPublishError as exc:
            if exc.ambiguous:
                operations.mark_unknown(op, "unconfirmed_write", exc.safe_message, provider_ids={"ad_id": ad_id})
                operations.notify_unresolved(db, op)
                _audit(db, None, op, "Meta ad pause unconfirmed", f"Meta did not confirm pausing ad {ad_id}; NADIA will not resend it.")
                db.flush()
                return op
            operations.reject(op, "provider_rejected", exc.safe_message, provider_ids={"ad_id": ad_id})
            db.commit()
            raise _meta_error(exc) from None
        try:
            read = client.read_object(ad_id, "id,status,effective_status")
            state = {"ad": {"id": ad_id, "status": read.get("status"), "effective_status": read.get("effective_status"),
                            "read_at": utcnow().isoformat(timespec="seconds")}}
        except MetaPublishError:
            state = {"ad": {"id": ad_id, "status": None, "effective_status": None, "read_error": True}}
    operations.confirm(op, provider_ids={"ad_id": ad_id}, provider_state=state)
    row.status = state["ad"].get("status") or row.status
    _audit(db, None, op, "Meta ad paused", f"Paused Meta ad {ad_id} ({row.ad_name or row.campaign_name or ad_id}).",
           "The ad was set to PAUSED on Meta: it stops spending.")
    db.flush()
    return op


def canonical_target(db: Session, *, campaign_id: str | None, ad_id: str | None = None) -> str:
    """One operation key per provider object tree, whichever entry point addresses it (Ad Studio draft, synced campaign,
    synced ad, agent, background): the publishing draft's key when NADIA published the campaign (or the ad), otherwise
    the Meta campaign. The journal's unique open-operation index then protects the whole tree."""
    draft = (draft_for_meta_object(db, campaign_id=campaign_id) if campaign_id else None) or (
        draft_for_meta_object(db, ad_id=ad_id) if ad_id else None)
    if draft is not None:
        return operations.draft_target(draft.id)
    return f"meta_campaign:{campaign_id}" if campaign_id else f"meta_ad:{ad_id}"


def draft_for_meta_object(db: Session, *, ad_id: str | None = None, campaign_id: str | None = None) -> AdsStudioDraft | None:
    """The workspace's Ad Studio draft that published this Meta ad / campaign (tenant-scoped query)."""
    if ad_id:
        from sqlalchemy import or_

        from .studio import multi

        # Ad 1 (``ad_id``) or an extra ad of a multi-ad draft (``ad_id_2`` … ``ad_id_4``).
        return db.scalar(select(AdsStudioDraft).where(AdsStudioDraft.mode == "live",
                                                      or_(*(AdsStudioDraft.meta_ids[k].astext == str(ad_id) for k in multi.all_ad_keys())))
                         .limit(1))
    if campaign_id:
        return db.scalar(select(AdsStudioDraft).where(AdsStudioDraft.mode == "live",
                                                      AdsStudioDraft.meta_ids["campaign_id"].astext == str(campaign_id)))
    return None


# ------------------------------------------------------------------------------------------------ duplicate / declare
def duplicate_draft(db: Session, settings: Settings, draft_id: str, *, member_id: str | None, campaign_id: str | None = None) -> AdsStudioDraft:
    """A new **local dry-run** draft with the same brief, copy, targeting, destination and picture. Never a Meta object;
    no Meta ids, results or compliance declaration are copied (the declaration is a per-ad decision)."""
    from .studio import service as studio

    source = _draft(db, draft_id, image=True)
    brief = {k: v for k, v in (source.brief or {}).items() if k != "special_ad_category"}
    campaign = db.get(Campaign, campaign_id) if campaign_id else None
    if campaign_id and campaign is None:
        raise UnprocessableError("That campaign does not exist in this workspace.", details={"field": "campaignId"})
    copy = {k: v for k, v in (source.copy or {}).items() if k != "variants"}
    draft = AdsStudioDraft(
        id=f"ads_{secrets.token_hex(8)}", brief=brief, copy=copy, targeting=dict(source.targeting or {}), mode="dry_run", status="built",
        guardrails=dict(source.guardrails or {}), platform=source.platform or "both", campaign_id=campaign.id if campaign else None,
        result={"duplicated_from": source.id, **({"image_source": (source.result or {}).get("image_source")} if source.image else {})},
        meta_ids={}, created_by_member_id=member_id, error=None, image=source.image, image_content_type=source.image_content_type)
    studio._rebuild_payload(draft, settings, db)
    db.add(draft)
    db.flush()
    from app.models import AdsStudioAdImage

    for position, (data, content_type) in studio.extra_images_of(db, source).items():  # ads 2–4 keep their own pictures
        db.add(AdsStudioAdImage(draft_id=draft.id, position=position, image=data, image_content_type=content_type))
    db.flush()
    from .studio import media as media_store

    media_store.copy_all(db, source.id, draft)  # videos, thumbnails and carousel card pictures
    if campaign is not None:
        campaign.studio_draft_id = draft.id
        db.flush()
    record_user_change(db, category="campaigns", kind="Ad Updated", icon="campaign", title="Ad Studio: draft duplicated",
                       summary=f"Draft {draft.id} copied from {source.id} as a local dry run.", target_label=draft.id, target_to="/ads/studio",
                       module="Ads", payload={"draftId": draft.id, "from": source.id, "campaignId": draft.campaign_id},
                       narrative_suffix="Saved in NADIA only: nothing was created on Meta, and no Meta ids were copied.")
    return draft


def declare_special_category(db: Session, settings: Settings, draft_id: str, *, categories: list[str], statement: str,
                             member_id: str, member_name: str) -> AdsStudioDraft:
    """X-13 / D-12: an Owner/Admin declares the draft's special ad category (``NONE`` included), with a statement. Only
    before publishing: Meta sets the category when the campaign is created."""
    from .studio import service as studio

    draft = _draft(db, draft_id, lock=True)
    if draft.mode == "live":
        raise ConflictError("This ad is already on Meta; its special ad category was set when it was created.")
    try:
        cats = special_categories.normalize(categories)
    except ValueError as exc:
        raise UnprocessableError(str(exc), details={"field": "categories"}) from None
    text = " ".join((statement or "").split())
    if len(text) < 10:
        raise UnprocessableError("Explain the basis for this declaration (at least 10 characters).", details={"field": "statement"})
    now = utcnow().isoformat(timespec="seconds")
    draft.brief = {**(draft.brief or {}), "special_ad_category": {
        "status": "declared", "categories": cats, "country": [special_categories.COUNTRY] if any(c != "NONE" for c in cats) else [],
        "declared_by": member_name, "declared_by_member_id": member_id, "declared_at": now, "statement": text[:1000],
        "decision": "D-12 pending (per-ad declaration)"}}
    studio._rebuild_payload(draft, settings, db)
    record_user_change(db, category="campaigns", kind="Ad Updated", icon="campaign", title="Ad Studio: special ad category declared",
                       summary=f"{member_name} declared {', '.join(cats)} for draft {draft.id}.", target_label=draft.id, target_to="/ads/studio",
                       module="Ads", payload={"draftId": draft.id, "categories": cats, "statement": text[:300], "decision": "D-12 pending"},
                       narrative_suffix="Eko's campaign classification (D-12) is still pending; this is a per-ad declaration.")
    db.flush()
    return draft


# ------------------------------------------------------------------------------------------------ campaign view
def campaign_meta_info(db: Session, campaigns: list[Campaign]) -> dict[str, dict]:
    """For campaigns linked to a published ad: Meta's status as last confirmed, and any open operation."""
    ids = [c.studio_draft_id for c in campaigns if c.studio_draft_id]
    if not ids:
        return {}
    drafts = {d.id: d for d in db.scalars(select(AdsStudioDraft).where(AdsStudioDraft.id.in_(ids), AdsStudioDraft.mode == "live"))}
    open_ops = {o.draft_id: o for o in db.scalars(select(AdsOperation).where(
        AdsOperation.draft_id.in_(list(drafts)), AdsOperation.state.in_(("pending", "in_progress", "unknown", "reconciliation_required"))))}
    out: dict[str, dict] = {}
    for c in campaigns:
        d = drafts.get(c.studio_draft_id or "")
        if d is None:
            continue
        ps = (d.result or {}).get("provider_state") or {}
        campaign_obj = (ps.get("objects") or {}).get("campaign") or {}
        op = open_ops.get(d.id)
        out[c.id] = {
            "managed_by_meta": True, "draft_id": d.id, "desired_status": "active" if d.status == "active" else
            ("paused" if d.status == "built" else d.status),
            "configured_status": campaign_obj.get("status"), "effective_status": campaign_obj.get("effective_status"),
            "status_source": ps.get("source"), "status_read_at": ps.get("read_at"),
            "operation": {"id": op.id, "operation": op.operation, "state": op.state} if op else None,
            "daily_budget": float((d.targeting or {}).get("daily_budget") or 0), "draft_status": d.status,
        }
    return out
