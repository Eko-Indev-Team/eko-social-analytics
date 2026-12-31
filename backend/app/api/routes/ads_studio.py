"""Ad Studio routes (port of AdMarketer ``/``, ``/run``, ``/activate``, ``/refresh_insights``). All behind ``require_auth``.

    GET    /ads/studio/options                          read   · angles, CTAs, captions, districts, capabilities
    GET    /ads/studio/villages?district=               read   · villages (with PIN codes) of one district
    POST   /ads/studio/copy                             write  · locked caption or AI copy (labelled fallback without AI)
    POST   /ads/studio/targeting                        read   · preview targeting for districts/villages
    POST   /ads/studio/drafts                           write  · build a DRY RUN draft (exact payload stored, nothing sent);
                                                                 platform, campaignId, website or lead_form destination
    GET    /ads/studio/drafts?platform=&campaignId=&metaAdId= · GET /ads/studio/drafts/{id}
    DELETE /ads/studio/drafts/{id}                      write  · dry-run drafts only
    PUT    /ads/studio/drafts/{id}/image                write  · raw JPEG/PNG/WebP body (Content-Type header), ≤ 8 MB
    DELETE /ads/studio/drafts/{id}/image                write
    POST   /ads/studio/drafts/{id}/image/generate       write  · Pollinations, only when AD_STUDIO_IMAGE_PROVIDER=pollinations
    GET    /ads/studio/drafts/{id}/image                read
    PUT    /ads/studio/drafts/{id}/ads                  write  · several ads, one budget: replace ads 2–4 (copy) of a dry run
    PUT    /ads/studio/drafts/{id}/ads/{n}/image        write  · picture of ad n (2–4); DELETE removes it (ad 1's is used)
    GET    /ads/studio/drafts/{id}/ads/{n}/image        read
    PUT    /ads/studio/drafts/{id}/format               write  · single image / single video / carousel (2–10 cards) for ad n
    PUT    /ads/studio/drafts/{id}/media/{n}/{slot}/image write · thumbnail or carousel card picture (≤ 8 MB)
    POST   /ads/studio/drafts/{id}/media/{n}/{slot}/video write · begin a video upload (MP4/MOV, ≤ 100 MB) in 8 MB parts:
    PUT    /ads/studio/drafts/{id}/media/{mid}/chunk?seq=  write · one part · POST …/{mid}/complete checks and attaches it
    GET    /ads/studio/drafts/{id}/media/{mid}          read   · the file (byte ranges) · DELETE removes it
    POST   /ads/studio/drafts/{id}/meta-preview         ads:manage · upload media to the ad account, Meta's previews (6 placements)
    GET    /ads/studio/existing-targets                 read   · synced campaigns + ad sets new ads can be added to (no Meta call)
    GET    /ads/studio/existing-targets/{adSetId}       read   · that ad set read live from Meta (read-only; demo refused)
    POST   /ads/studio/drafts/existing                  write  · dry-run draft adding 1–4 ads to an existing ad set (its budget)
    POST   /ads/studio/drafts/{id}/publish              ads:manage · LIVE: create Campaign/Ad Set/Ad on Meta, all PAUSED
    POST   /ads/studio/drafts/{id}/activate             ads:manage · LIVE: set ACTIVE (body confirms the daily budget)
    GET    /ads/studio/drafts/{id}/insights             read   · real Meta numbers for a live draft; dry run → no metrics
    POST   /ads/studio/drafts/{id}/delivery             ads:manage · LIVE: provider-backed pause / resume (resume confirms budget)
    GET    /ads/studio/drafts/{id}/eligibility?action=  read   · spending eligibility (live read-only account check)
    POST   /ads/studio/drafts/{id}/duplicate            write  · a local dry-run copy (never a Meta object, no Meta ids)
    POST   /ads/studio/drafts/{id}/special-ad-category  ads:manage · declare the special ad category (X-13; D-12 pending)
    GET    /ads/studio/operations?draftId=&state=       read   · the advertising operation journal (P0-2)
    GET    /ads/studio/operations/{id}                  read
    POST   /ads/studio/operations/{id}/reconcile        ads:manage · "Check with Meta": read-only reconciliation
    POST   /ads/studio/operations/{id}/resolve          ads:manage · an Owner/Admin records what Ads Manager shows
    GET    /ads/studio/account-balance                  read   · the ad account's amount due + NADIA's GST estimate (live read)
    GET    /ads/studio/spending-policy                  read   · D-11 workspace daily spending limit
    PUT    /ads/studio/spending-policy                  ads:manage · set / remove it (explicit confirmation)
    GET    /ads/studio/external-control                 read   · B3 may NADIA change campaigns made in Ads Manager
    PUT    /ads/studio/external-control                 Owner  · off / pause_only / full (audited, explicit confirmation)

Every Meta-changing route accepts an ``Idempotency-Key`` header: the same key and request returns the recorded outcome
without sending anything again; the same key with a different request is refused (422 ``idempotency_key_reused``).
Demonstration workspaces never change Meta (409 ``demo_workspace``).

State-changing routes need the CSRF header (enforced by ``require_auth``).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Body, Header, Path, Query, Request, Response, status
from sqlalchemy.orm import object_session
from starlette.concurrency import run_in_threadpool

from app.ai.service import AIGateway
from app.api.deps import DB, Ctx, commit, require
from app.core.errors import ApiError, UnprocessableError
from app.models import AdsStudioDraft
from app.schemas import ads_studio as s
from app.services.ads import balance as ads_balance, controls, copies, edits, eligibility as ads_eligibility, operations as ads_operations, write_policy
from app.services.ads.studio import adcopy, audience, compatibility, existing, formats, images, leadform, media as media_store, multi, previews, rules, service, special_categories, targeting as tg
from app.services.ads.studio import meta_preview
from app.services.demo_policy import is_demo_workspace

router = APIRouter(prefix="/ads/studio", tags=["ads studio"])

DraftId = Annotated[str, Path(min_length=5, max_length=64, pattern=r"^ads_[a-f0-9]+$")]
AdPosition = Annotated[int, Path(ge=2, le=4)]
MetaObjectId = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[0-9]{1,64}$")]
OperationId = Annotated[str, Path(min_length=5, max_length=40, pattern=r"^aop_[a-z0-9_]+$")]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)]


class PayloadTooLargeError(ApiError):
    status_code = 413
    code = "payload_too_large"


# ------------------------------------------------------------------------------------------------ helpers
def _settings(request: Request):
    return request.app.state.settings


def _meta_transport(request: Request):
    """Tests inject an ``httpx.MockTransport`` here; production uses the real network."""
    return getattr(request.app.state, "ads_studio_meta_transport", None)


def _gateway(request: Request, db, ctx) -> AIGateway | None:
    settings = _settings(request)
    if not settings.ai_enabled:
        return None
    factory = getattr(request.app.state, "ads_studio_ai_provider_factory", None)
    return AIGateway(settings, db, ctx.workspace_id, provider_factory=factory)


def _copy_out(copy: dict) -> s.AdCopyOut:
    g = copy.get("guardrails") or {}
    return s.AdCopyOut(
        headline_line1=copy.get("headline_line1") or "", headline_line2=copy.get("headline_line2") or "", subheading=copy.get("subheading") or "",
        primary_text=copy.get("primary_text") or "", description=copy.get("description") or "", bullets=list(copy.get("bullets") or []),
        cta_text=copy["cta_text"], cta=copy["cta"], headline=copy.get("headline") or "", angle=copy.get("angle") or "general_opportunity",
        source=copy.get("source") or "custom", caption_index=copy.get("caption_index"), ai_model=copy.get("ai_model"), note=copy.get("note"),
        guardrails=s.CopyGuardrailsOut(ok=g.get("ok", True), violations=g.get("violations", []), removed_phrases=g.get("removed_phrases", []),
                                       cta_replaced=g.get("cta_replaced", False)),
        **_format_out(copy))


def _format_out(copy: dict) -> dict:
    return dict(format=formats.format_of(copy), cards=[s.CarouselCardOut(**{k: c.get(k) for k in ("key", "headline", "description", "link")},
                                                                         has_video=bool(c.get("has_video"))) for c in copy.get("cards") or []],
                multi_share_optimized=bool(copy.get("multi_share_optimized", True)), end_card=bool(copy.get("end_card", True)))


def _media_out(d: AdsStudioDraft) -> list[s.MediaOut]:
    return [s.MediaOut(id=m.id, position=m.position, slot=m.slot, kind=m.kind, content_type=m.content_type, size_bytes=m.size_bytes,
                       received_bytes=m.received_bytes, status=m.status, duration_ms=m.duration_ms, chunk_bytes=media_store.CHUNK_BYTES,
                       url=f"/api/v1/ads/studio/drafts/{d.id}/media/{m.id}" if m.status == "ready" else None)
            for m in media_store.list_for(object_session(d), d.id)]


def _targeting_out(t: dict) -> s.TargetingOut:
    return s.TargetingOut(
        districts=t.get("districts", []), removed=t.get("removed", []),
        anchors=[s.AnchorOut(**a) for a in t.get("anchors", [])], villages=[s.VillageOut(**v) for v in t.get("villages", [])],
        pincodes=t.get("pincodes", []), unresolved_districts=t.get("unresolved_districts", []),
        states=t.get("states") or [], region_states=t.get("region_states") or [], narrowed_states=t.get("narrowed_states") or {}, age_min=t["age_min"], age_max=t["age_max"],
        gender=t["gender"], daily_budget=t["daily_budget"], schedule_days=t["schedule_days"], placements=t["placements"],
        meta_targeting=t.get("meta_targeting", {}), notes=t.get("notes", []),
        detailed_targeting=[s.DetailedTargetingIn(**x) for x in t.get("detailed_targeting") or []])


def _lead_form_out(spec: dict | None) -> s.LeadFormOut | None:
    if spec is None:
        return None
    mapping = leadform.field_map(spec)
    return s.LeadFormOut(
        intro=spec.get("intro") or "", privacy_policy_url=spec.get("privacy_policy_url") or "", thank_you_text=spec.get("thank_you_text") or "",
        questions=[s.LeadFormQuestionOut(key=q["key"], type=q["type"], label=q["label"], options=q.get("options")) for q in spec.get("questions", [])],
        qualification_mapping={"pincode": mapping["pincode"], "education": mapping["education"], "canInvest": mapping["can_invest"],
                               "esaf": mapping["esaf"]})


def _iso(value) -> str:
    return value.isoformat(timespec="seconds") if value else ""


def _summary_fields(d: AdsStudioDraft, names: dict[str, str]) -> dict:
    has_image = d.image_content_type is not None
    return dict(
        id=d.id, ad_account_id=d.ad_account_id, platform=d.platform or "both", campaign_id=d.campaign_id,
        destination_type="lead_form" if service.destination_of(d).get("type") == "lead_form" else "website",
        status=d.status, mode=d.mode, created_at=_iso(d.created_at), updated_at=_iso(d.updated_at),
        created_by_name=names.get(d.created_by_member_id or ""), headline=(d.copy or {}).get("headline") or "",
        angle=(d.brief or {}).get("angle") or "general_opportunity", objective=(d.brief or {}).get("objective") or "leads",
        copy_source=(d.copy or {}).get("source") or "custom", districts=(d.targeting or {}).get("districts", []),
        pincode_count=len((d.targeting or {}).get("pincodes", [])), daily_budget=float((d.targeting or {}).get("daily_budget") or 0),
        has_image=has_image, image_url=f"/api/v1/ads/studio/drafts/{d.id}/image" if has_image else None,
        meta_ids=s.MetaIdsOut(**{k: v for k, v in (d.meta_ids or {}).items() if k in s.MetaIdsOut.model_fields}), error=d.error)


def _ad_account_choices(db, workspace_id: str) -> list[dict]:
    """P1-24: the selected ad accounts a draft may name, as {id, name, environment, isDefault}."""
    from app.services.facebook import business, queries

    row = business.connection(db, workspace_id)
    return [] if row is None or not row.ad_account_id else [a.model_dump(by_alias=True) for a in queries.selected_ad_accounts_out(db, row)]


def _studio_settings(request: Request, db, ctx, ad_account_id: str | None = None):
    settings = _settings(request)
    try:
        return service.ads_sync.credentials(db, settings, ctx.workspace_id, publish=True, ad_account_id=ad_account_id)
    except service.business.BusinessAccessError:
        # ADS-OAUTH-4: no publish credential, but a selected Page still names the dry-run preview (never an env Page).
        identity = service.business.ad_identity(db, ctx.workspace_id)
        return settings.model_copy(update={"meta_ads_access_token": None, "meta_ads_publish_account_id": None,
                                           "meta_ads_page_id": identity["page_id"] if identity else None,
                                           "meta_ads_pixel_id": None})


def _draft_out(request: Request, db, ctx, d: AdsStudioDraft) -> s.DraftOut:
    settings = _studio_settings(request, db, ctx)
    names = service.member_names(db, {d.created_by_member_id} if d.created_by_member_id else set())
    live_ok = not service.publish_missing(settings) or bool(service.instagram_ad_accounts(db, settings))
    result = d.result or {}
    notes: list[str] = []
    if d.mode == "dry_run":
        notes.append(service.DRY_RUN_NOTE)
        if not live_ok:
            notes.append("Live publishing is not configured (needs " + ", ".join(service.publish_missing(settings)) + ", or an Instagram "
                         "account connected with Meta Unified login and the ads_management permission).")
    else:
        notes.append(service.UNTESTED_LIVE_NOTE)
        if d.status == "built":
            notes.append("Created PAUSED on Meta: nothing spends until you activate it.")
    missing_media = service.media_missing(db, d) if d.mode == "dry_run" else []
    if d.image_content_type is None and formats.format_of(d.copy) == "image":
        notes.append("No picture yet: upload one" + (" or generate one" if settings.ad_studio_image_provider == "pollinations" else "") +
                     " (required for a live publish).")
    notes.extend(m for m in missing_media if not m.endswith("add a picture."))
    notes.append(service.COMPOSE_NOTE)
    dest = service.destination_of(d)
    spec = service.lead_form_of(d)
    if spec is not None:
        if d.mode == "dry_run" and not (spec.get("privacy_policy_url") or settings.meta_ads_lead_form_privacy_url):
            notes.append("The lead form has no privacy policy link yet: Meta requires one before it can be published.")
        if (gap := leadform.missing_fields_note(spec)):
            notes.append(gap)
    brief = {**{k: v for k, v in (d.brief or {}).items() if k != "destination"}, "destination": dest.get("type", "website")}
    meta_complete = multi.published_complete(d)
    target_info = existing.info(db, d)
    demo = is_demo_workspace(db, ctx.workspace_id)
    manage = ctx.can("ads:manage")
    combo = compatibility.evaluate((d.brief or {}).get("objective") or "leads", dest.get("type", "website"),
                                   pixel_configured=bool(settings.meta_ads_pixel_id))
    declaration = special_categories.declaration_of(d.brief)
    op = ads_operations.latest_for_draft(db, d.id)
    unresolved_op = op is not None and op.state in ("unknown", "reconciliation_required")
    open_op = op is not None and op.state in ("pending", "in_progress", "unknown", "reconciliation_required")
    activated_before = bool(result.get("activated_at"))
    if demo:
        notes.insert(0, "Demonstration workspace: NADIA never sends changes to Meta from here. The payload below is what would be "
                        "sent; nothing is published, started or paused.")
    if target_info is not None:
        tgt = (d.brief or {}).get("target") or {}
        # The existing ad set's own objective and destination (checked when read and again before sending).
        combo = compatibility.Combination(objective=(d.brief or {}).get("objective") or "leads", destination="website",
                                          status=compatibility.SUPPORTED if tgt.get("supported") else compatibility.UNSUPPORTED,
                                          reason=tgt.get("reason"), optimization_goal=tgt.get("optimization_goal"),
                                          destination_type=tgt.get("destination_type"))
        notes.insert(0, f"Adds {multi.ad_count(d)} ad(s) to the existing ad set \"{target_info['ad_set_name']}\". They share its budget; NADIA "
                        "never changes that campaign or ad set.")
        if target_info["over_recommended"]:
            notes.append(f"With these, {target_info['ads_after']} ads would share this ad set's budget (more than "
                         f"{target_info['recommended_max']}): each gets less of it to learn from.")
        if not target_info["create_allowed"]:
            notes.append("The workspace does not allow NADIA to add ads to campaigns created in Ads Manager. The Owner can set "
                         "'Campaigns created in Ads Manager' to Full.")
    if d.mode == "dry_run" and combo.status != compatibility.SUPPORTED:
        notes.append("Cannot be published: " + (combo.reason or "unsupported objective and destination combination."))
    if d.mode == "dry_run" and declaration is None:
        notes.append(special_categories.D12_NOTE)
    names_op = service.member_names(db, {op.initiated_by_member_id} if op is not None and op.initiated_by_member_id else set())
    copy_reason = ("demo" if demo else "permission" if not manage else "operation_open" if open_op else
                   copies.copy_blocker(db, d) if d.mode == "live" else "not_published")
    return s.DraftOut(
        operation=ads_operations.operation_out(op, names_op) if op is not None else None,
        provider_state=result.get("provider_state"),
        special_ad_category=declaration or {"status": "undeclared", "note": special_categories.D12_NOTE},
        compatibility=combo.as_dict(),
        can_pause=d.mode == "live" and d.status == "active" and meta_complete and manage and not demo and not open_op,
        can_resume=d.mode == "live" and d.status == "built" and meta_complete and activated_before and manage and not demo and not open_op,
        can_declare_category=d.mode == "dry_run" and manage,
        can_resolve=unresolved_op and manage,
        workspace_demo=demo,
        can_copy=copy_reason is None,
        copy_blocked=copy_reason,
        edit_options=s.EditOptionsOut(**_edit_options(db, d, manage=manage, demo=demo, open_op=open_op)),
        extra_ads=_extra_ads_out(d), ad_count=multi.ad_count(d), max_ads=multi.MAX_ADS,
        existing_target=s.ExistingTargetOut(**target_info) if target_info is not None else None,
        **_summary_fields(d, names), brief=brief, copy_=_copy_out(d.copy), targeting=_targeting_out(d.targeting),
        destination=s.DestinationOut(type=dest.get("type", "website"), url=dest["url"], number=dest.get("number")),
        lead_form=_lead_form_out(spec),
        guardrails=s.DraftGuardrailsOut(max_daily_spend=(d.guardrails or {}).get("max_daily_spend"), target_cpa=(d.guardrails or {}).get("target_cpa")),
        image_source=result.get("image_source"), payload=d.payload or {},
        media=_media_out(d), media_missing=missing_media,
        can_preview_on_meta=(d.mode == "dry_run" and live_ok and manage and not demo and not missing_media and not open_op),
        can_publish=(d.mode == "dry_run" and live_ok and manage and not missing_media and not demo
                     and combo.status == compatibility.SUPPORTED and declaration is not None and not open_op
                     and (target_info is None or target_info["create_allowed"])),
        can_activate=(d.mode == "live" and d.status == "built" and meta_complete and live_ok and manage and not demo
                      and not activated_before and not open_op),
        published_with=(f"@{via['username']}" if (via := result.get("publish_via") or {}).get("username") else
                        ("server" if d.mode == "live" else None)),
        published_at=result.get("published_at"), activated_at=result.get("activated_at"), notes=notes)


def _extra_ads_out(d: AdsStudioDraft) -> list[s.ExtraAdOut]:
    ids = d.meta_ids or {}
    return [s.ExtraAdOut(position=a["position"], headline=a.get("headline") or "", headline_line1=a.get("headline_line1") or "",
                         headline_line2=a.get("headline_line2") or "", primary_text=a.get("primary_text") or "",
                         description=a.get("description") or "", cta_text=a.get("cta_text") or "", cta=a.get("cta") or "",
                         has_image=bool(a.get("has_image")),
                         image_url=f"/api/v1/ads/studio/drafts/{d.id}/ads/{a['position']}/image" if a.get("has_image") else None,
                         creative_id=ids.get(f"creative_id_{a['position']}"), ad_id=ids.get(f"ad_id_{a['position']}"), **_format_out(a))
            for a in multi.extra_ads(d)]


def _edit_options(db, d: AdsStudioDraft, *, manage: bool, demo: bool, open_op: bool) -> dict:
    blocked = "demo" if demo else "permission" if not manage else "operation_open" if open_op else None
    if blocked or d.mode != "live":
        return {"ad_set": [], "ad": [], "reason": blocked or "not_published", "not_offered": dict(edits.NOT_OFFERED)}
    return edits.edit_options(db, d)


# ------------------------------------------------------------------------------------------------ options
@router.get("/options", response_model=s.StudioOptionsOut)
def studio_options(request: Request, db: DB, ctx: Ctx):
    settings = _studio_settings(request, db, ctx)
    datasets = service.load_datasets(db)
    missing = service.publish_missing(settings)
    ig_accounts = service.instagram_ad_accounts(db, settings)
    notes = [service.COMPOSE_NOTE, service.UNTESTED_LIVE_NOTE]
    if ig_accounts:
        notes.append("You can also publish with a connected Instagram account: the ad then uses that account's ad account and runs on "
                     "Instagram only." + ("" if settings.meta_ads_page_id else " Meta's guide asks for a Facebook Page too; without "
                                          "a selected Page Meta may reject the ad."))
    if not datasets:
        notes.append("Reference location data has not been imported, so districts have no map anchors. Run "
                     "`python -m scripts.import_admarketer_reference <dir>` on the server.")
    if not settings.ai_enabled:
        notes.append("AI copy generation is not configured (AI_PROVIDER=none): 'Generate' returns an approved locked caption, labelled as such.")
    policy = ads_eligibility.spending_policy(db)
    return s.StudioOptionsOut(
        compatibility=compatibility.matrix(pixel_configured=bool(settings.meta_ads_pixel_id)),
        special_ad_categories=list(special_categories.CATEGORIES[:-1]),
        special_ad_category_note=special_categories.D12_NOTE,
        special_ad_category_rules=special_categories.rules_out(),
        spending_policy=ads_eligibility.policy_out(policy, service.member_names(db, {policy.updated_by_member_id} if policy is not None
                                                                                and policy.updated_by_member_id else set())),
        workspace_demo=is_demo_workspace(db, ctx.workspace_id),
        ad_accounts=_ad_account_choices(db, ctx.workspace_id),
        angles=[s.OptionItem(id=a, label=rules.ANGLE_LABELS[a], description=rules.ANGLE_GUIDANCE[a]) for a in rules.APPROVED_ANGLES],
        ctas=[s.CtaOut(text=c, meta_type=rules.CTA_TO_META_TYPE[c]) for c in rules.APPROVED_CTAS],
        banned_phrases=list(rules.BANNED_PHRASES),
        locked_captions=[s.LockedCaptionOut(**c) for c in rules.locked_captions()],
        objectives=[s.OptionItem(id=k, label=k.capitalize(), description=v) for k, v in rules.OBJECTIVE_MAP.items()],
        genders=["all", "male", "female"], placements=["advantage", "manual"], languages=["hindi", "english"],
        districts=[s.DistrictOut(**d) for d in tg.districts_available(datasets)],
        reference_data_loaded=bool(datasets),
        defaults=s.StudioDefaultsOut(brief=dict(rules.DEFAULT_BRIEF),
                                     targeting={"ageMin": 21, "ageMax": 45, "gender": "all", "dailyBudget": 500, "scheduleDays": 7, "placements": "advantage"},
                                     destination_url=rules.DEFAULT_DESTINATION_URL, target_cpa=150, platform="both", destination="website",
                                     lead_form=_lead_form_out(leadform.default_spec(settings.meta_ads_lead_form_privacy_url))),
        capabilities=s.CapabilitiesOut(
            ai_copy=settings.ai_enabled, ai_provider=settings.ai_provider if settings.ai_enabled else None,
            image_generation=settings.ad_studio_image_provider == "pollinations", image_provider=settings.ad_studio_image_provider,
            image_upload=True, max_image_bytes=images.MAX_IMAGE_BYTES, accepted_image_types=list(images.ALLOWED_TYPES),
            max_video_bytes=media_store.MAX_VIDEO_BYTES, accepted_video_types=list(media_store.VIDEO_TYPES),
            video_chunk_bytes=media_store.CHUNK_BYTES,
            live_publish=not missing or bool(ig_accounts), live_publish_missing=missing,
            instagram_publish_accounts=[s.InstagramPublishAccountOut(id=c.id, username=c.username) for c in ig_accounts],
            can_edit=ctx.can("write"), can_publish=ctx.can("ads:manage"),
            facebook_page=_page_ref(db, ctx, settings),
            instagram_identity=_instagram_identity(db, ctx),
            ad_account_id=settings.meta_ads_publish_account_id,
            lead_form_publish=bool(settings.meta_ads_page_id) and (not missing or bool(ig_accounts)),
            lead_form_privacy_url_configured=bool(settings.meta_ads_lead_form_privacy_url)),
        notes=notes)


def _page_ref(db, ctx, settings) -> s.FacebookPageRefOut | None:
    if not settings.meta_ads_page_id:
        return None
    identity = service.business.ad_identity(db, ctx.workspace_id)
    name = identity["page_name"] if identity and identity["page_id"] == settings.meta_ads_page_id else None
    return s.FacebookPageRefOut(id=settings.meta_ads_page_id, name=name)


def _instagram_identity(db, ctx) -> s.InstagramIdentityRefOut | None:
    identity = service.business.ad_identity(db, ctx.workspace_id)
    if not identity or not identity["instagram_actor_id"]:
        return None
    return s.InstagramIdentityRefOut(id=identity["instagram_actor_id"], username=identity["instagram_username"])


@router.get("/villages", response_model=list[s.VillageOut])
def studio_villages(db: DB, district: Annotated[str, Query(min_length=1, max_length=80)]):
    return [s.VillageOut(**v) for v in tg.villages_for_district(service.load_datasets(db), district)]


# ------------------------------------------------------------------------------------------------ copy / targeting
@router.post("/copy", response_model=s.AdCopyOut, dependencies=[require("write")])
def studio_copy(request: Request, db: DB, ctx: Ctx, body: s.CopyRequestIn):
    brief = adcopy.normalize_brief(body.brief.model_dump())
    if body.mode == "locked":
        return _copy_out(adcopy.locked_copy(body.caption_index or 1, angle=brief["angle"]))
    gateway = _gateway(request, db, ctx)
    try:
        copy = adcopy.generate_copy(brief, gateway)
    finally:
        if gateway is not None:
            gateway.close()
    return commit(db, _copy_out(copy))  # AI usage records are durable even if the client goes away


@router.post("/targeting", response_model=s.TargetingOut)
def studio_targeting(db: DB, body: s.TargetingIn):
    if body.age_min > body.age_max:
        raise UnprocessableError("Minimum age must not be above maximum age.")
    return _targeting_out(tg.resolve(service.load_datasets(db), **body.model_dump(exclude=set(service.DELIVERY_KEYS))))


# ------------------------------------------------------------------------------------------------ drafts
@router.post("/drafts", response_model=s.DraftOut, status_code=status.HTTP_201_CREATED, dependencies=[require("write")])
def create_draft(request: Request, db: DB, ctx: Ctx, body: s.DraftCreateIn):
    account = service.chosen_ad_account(db, ctx.workspace_id, body.ad_account_id)
    draft = service.create_draft(db, _studio_settings(request, db, ctx, account), ad_account_id=account, member_id=ctx.member_id, brief=body.brief.model_dump(), copy=body.copy_.model_dump(),
                                 targeting_in=body.targeting.model_dump(), destination=body.destination.model_dump(), target_cpa=body.target_cpa,
                                 platform=body.platform, campaign_id=body.campaign_id,
                                 lead_form=body.lead_form.model_dump() if body.lead_form else None,
                                 extra_ads=[a.model_dump() for a in body.extra_ads])
    return commit(db, _draft_out(request, db, ctx, draft))


# ------------------------------------------------------------------------------------------------ several ads, one budget
@router.get("/existing-targets", response_model=s.ExistingTargetsOut)
def existing_targets(db: DB, ctx: Ctx):
    """Synced campaigns and their ad sets (from the last sync: no Meta call)."""
    return s.ExistingTargetsOut(**existing.list_targets(db, ctx.workspace_id))


@router.get("/existing-targets/{ad_set_id}", response_model=s.ExistingAdSetOut)
def existing_target(request: Request, db: DB, ctx: Ctx, ad_set_id: MetaObjectId):
    """The ad set read live from Meta with a read-only client (a demo workspace is refused before any Meta call)."""
    target = existing.read_target(db, _settings(request), ctx.workspace_id, ad_set_id, transport=_meta_transport(request))
    keys = s.ExistingAdSetOut.model_fields
    return s.ExistingAdSetOut(**{k: v for k, v in target.items() if k in keys},
                              budget_level=target["budget"]["level"], budget_kind=target["budget"]["kind"],
                              budget_amount=target["budget"]["amount"], recommended_max=multi.RECOMMENDED_ACTIVE,
                              **existing.control_info(db, ctx.workspace_id, target["campaign_id"]))


@router.post("/drafts/existing", response_model=s.DraftOut, status_code=status.HTTP_201_CREATED, dependencies=[require("write")])
def create_existing_draft(request: Request, db: DB, ctx: Ctx, body: s.ExistingDraftIn):
    """A dry-run draft adding 1–4 ads to an existing ad set. Publishing it creates the ads PAUSED (``ads:manage``, write
    policy ``create_ad``); nothing about the campaign or ad set changes."""
    draft = existing.create_draft(db, _studio_settings(request, db, ctx), member_id=ctx.member_id, workspace_id=ctx.workspace_id,
                                  campaign_id=body.campaign_id, ad_set_id=body.ad_set_id, ads=[a.model_dump() for a in body.ads],
                                  url=body.url, product=body.product, angle=body.angle, transport=_meta_transport(request))
    return commit(db, _draft_out(request, db, ctx, draft))


@router.put("/drafts/{draft_id}/ads", response_model=s.DraftOut, dependencies=[require("write")])
def set_extra_ads(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, body: s.ExtraAdsIn):
    draft = service.set_extra_ads(db, _studio_settings(request, db, ctx), draft_id, [a.model_dump() for a in body.ads])
    return commit(db, _draft_out(request, db, ctx, draft))


@router.get("/drafts", response_model=list[s.DraftSummaryOut])
def list_drafts(db: DB, limit: Annotated[int, Query(ge=1, le=200)] = 50,
                platform: Annotated[Literal["all", "facebook", "instagram", "both"] | None, Query()] = None,
                campaign_id: Annotated[str | None, Query(alias="campaignId", max_length=80)] = None,
                meta_ad_id: Annotated[str | None, Query(alias="metaAdId", pattern=r"^[A-Za-z0-9_]{1,64}$")] = None):
    drafts = service.list_drafts(db, limit, platform=platform, campaign_id=campaign_id, meta_ad_id=meta_ad_id)
    names = service.member_names(db, {d.created_by_member_id for d in drafts if d.created_by_member_id})
    return [s.DraftSummaryOut(**_summary_fields(d, names)) for d in drafts]


@router.get("/drafts/{draft_id}", response_model=s.DraftOut)
def get_draft(request: Request, db: DB, ctx: Ctx, draft_id: DraftId):
    return _draft_out(request, db, ctx, service.get_draft(db, draft_id))


@router.delete("/drafts/{draft_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[require("write")])
def delete_draft(db: DB, draft_id: DraftId):
    service.delete_draft(db, draft_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------------------------------------ picture
@router.put("/drafts/{draft_id}/image", response_model=s.DraftOut, dependencies=[require("write")],
            openapi_extra={"requestBody": {"content": {t: {"schema": {"type": "string", "format": "binary"}} for t in images.ALLOWED_TYPES}}})
async def upload_image(request: Request, db: DB, ctx: Ctx, draft_id: DraftId):
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > images.MAX_IMAGE_BYTES:
        raise PayloadTooLargeError(f"The picture is too large (max {images.MAX_IMAGE_BYTES // (1024 * 1024)} MB).")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > images.MAX_IMAGE_BYTES:
            raise PayloadTooLargeError(f"The picture is too large (max {images.MAX_IMAGE_BYTES // (1024 * 1024)} MB).")

    def _store() -> s.DraftOut:  # database work off the event loop
        draft = service.set_image(db, _studio_settings(request, db, ctx), draft_id, bytes(data), request.headers.get("content-type"), source="upload")
        return commit(db, _draft_out(request, db, ctx, draft))

    return await run_in_threadpool(_store)


@router.delete("/drafts/{draft_id}/image", response_model=s.DraftOut, dependencies=[require("write")])
def delete_image(request: Request, db: DB, ctx: Ctx, draft_id: DraftId):
    draft = service.clear_image(db, _studio_settings(request, db, ctx), draft_id)
    return commit(db, _draft_out(request, db, ctx, draft))


@router.post("/drafts/{draft_id}/image/generate", response_model=s.DraftOut, dependencies=[require("write")])
def generate_image(request: Request, db: DB, ctx: Ctx, draft_id: DraftId):
    draft = service.generate_image(db, _studio_settings(request, db, ctx), draft_id, transport=getattr(request.app.state, "ads_studio_image_transport", None))
    return commit(db, _draft_out(request, db, ctx, draft))


@router.get("/drafts/{draft_id}/image")
def get_image(db: DB, draft_id: DraftId):
    data, content_type = service.image_of(db, draft_id)
    return Response(content=data, media_type=content_type,
                    headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})


@router.put("/drafts/{draft_id}/ads/{position}/image", response_model=s.DraftOut, dependencies=[require("write")],
            openapi_extra={"requestBody": {"content": {t: {"schema": {"type": "string", "format": "binary"}} for t in images.ALLOWED_TYPES}}})
async def upload_ad_image(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, position: AdPosition):
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > images.MAX_IMAGE_BYTES:
        raise PayloadTooLargeError(f"The picture is too large (max {images.MAX_IMAGE_BYTES // (1024 * 1024)} MB).")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > images.MAX_IMAGE_BYTES:
            raise PayloadTooLargeError(f"The picture is too large (max {images.MAX_IMAGE_BYTES // (1024 * 1024)} MB).")

    def _store() -> s.DraftOut:
        draft = service.set_ad_image(db, _studio_settings(request, db, ctx), draft_id, position, bytes(data), request.headers.get("content-type"))
        return commit(db, _draft_out(request, db, ctx, draft))

    return await run_in_threadpool(_store)


@router.delete("/drafts/{draft_id}/ads/{position}/image", response_model=s.DraftOut, dependencies=[require("write")])
def delete_ad_image(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, position: AdPosition):
    draft = service.clear_ad_image(db, _studio_settings(request, db, ctx), draft_id, position)
    return commit(db, _draft_out(request, db, ctx, draft))


@router.get("/drafts/{draft_id}/ads/{position}/image")
def get_ad_image(db: DB, draft_id: DraftId, position: AdPosition):
    data, content_type = service.ad_image_of(db, draft_id, position)
    return Response(content=data, media_type=content_type,
                    headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})


# ------------------------------------------------------------------------------------------------ video and carousel
MediaPosition = Annotated[int, Path(ge=1, le=4)]
MediaSlot = Annotated[str, Path(min_length=5, max_length=40, pattern=r"^(video|thumbnail|card-[a-z0-9]{4,12}(-video)?)$")]
MediaId = Annotated[str, Path(min_length=5, max_length=64, pattern=r"^med_[a-f0-9]+$")]


async def _read_body(request: Request, limit: int, message: str) -> bytes:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > limit:
        raise PayloadTooLargeError(message)
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise PayloadTooLargeError(message)
    return bytes(data)


@router.put("/drafts/{draft_id}/format", response_model=s.DraftOut, dependencies=[require("write")])
def set_format(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, body: s.AdFormatIn):
    """Single image / single video / carousel (2–10 cards) for ad ``position`` (1–4) of a dry-run draft."""
    draft = service.set_format(db, _studio_settings(request, db, ctx), draft_id, body.position,
                               body.model_dump(include={"format", "cards", "multi_share_optimized", "end_card"}))
    return commit(db, _draft_out(request, db, ctx, draft))


@router.put("/drafts/{draft_id}/media/{position}/{slot}/image", response_model=s.DraftOut, dependencies=[require("write")],
            openapi_extra={"requestBody": {"content": {t: {"schema": {"type": "string", "format": "binary"}} for t in images.ALLOWED_TYPES}}})
async def upload_media_image(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, position: MediaPosition, slot: MediaSlot):
    """A video's thumbnail or a carousel card's picture (raw JPEG / PNG / WebP body, ≤ 8 MB)."""
    data = await _read_body(request, images.MAX_IMAGE_BYTES, f"The picture is too large (max {images.MAX_IMAGE_BYTES // (1024 * 1024)} MB).")

    def _store() -> s.DraftOut:
        draft = service.put_media_image(db, _studio_settings(request, db, ctx), draft_id, position, slot, data, request.headers.get("content-type"))
        return commit(db, _draft_out(request, db, ctx, draft))

    return await run_in_threadpool(_store)


@router.post("/drafts/{draft_id}/media/{position}/{slot}/video", response_model=s.MediaOut, status_code=status.HTTP_201_CREATED,
             dependencies=[require("write")])
def start_video_upload(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, position: MediaPosition, slot: MediaSlot, body: s.VideoUploadIn):
    """Begin a video upload (MP4 / MOV). Send the parts with PUT …/media/{id}/chunk?seq=N, then POST …/complete."""
    row = service.start_media_video(db, draft_id, position, slot, size=body.size, content_type=body.content_type)
    out = s.MediaOut(id=row.id, position=row.position, slot=row.slot, kind=row.kind, content_type=row.content_type, size_bytes=row.size_bytes,
                     received_bytes=0, status=row.status, chunk_bytes=media_store.CHUNK_BYTES)
    return commit(db, out)


@router.put("/drafts/{draft_id}/media/{media_id}/chunk", response_model=s.MediaOut, dependencies=[require("write")],
            openapi_extra={"requestBody": {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
async def upload_video_chunk(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, media_id: MediaId, seq: int = Query(ge=0, le=10_000)):
    data = await _read_body(request, media_store.CHUNK_BYTES, "Upload parts are at most 8 MB.")

    def _store() -> s.MediaOut:
        row = service.put_media_chunk(db, draft_id, media_id, seq, data)
        return commit(db, s.MediaOut(id=row.id, position=row.position, slot=row.slot, kind=row.kind, content_type=row.content_type,
                                     size_bytes=row.size_bytes, received_bytes=row.received_bytes, status=row.status,
                                     chunk_bytes=media_store.CHUNK_BYTES))

    return await run_in_threadpool(_store)


@router.post("/drafts/{draft_id}/media/{media_id}/complete", response_model=s.DraftOut, dependencies=[require("write")])
def complete_video_upload(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, media_id: MediaId):
    """Check the whole video (size, MP4/MOV signature, 1 s – 241 min) and attach it to the ad."""
    try:
        draft = service.complete_media_video(db, _studio_settings(request, db, ctx), draft_id, media_id)
    except UnprocessableError:
        db.commit()  # a rejected file is removed for good
        raise
    return commit(db, _draft_out(request, db, ctx, draft))


@router.delete("/drafts/{draft_id}/media/{media_id}", response_model=s.DraftOut, dependencies=[require("write")])
def delete_media(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, media_id: MediaId):
    draft = service.delete_media(db, _studio_settings(request, db, ctx), draft_id, media_id)
    return commit(db, _draft_out(request, db, ctx, draft))


@router.get("/drafts/{draft_id}/media/{media_id}")
def get_media(db: DB, draft_id: DraftId, media_id: MediaId, range_: Annotated[str | None, Header(alias="Range", max_length=100)] = None):
    """The file itself (videos support byte ranges, so the browser can seek and grab a thumbnail frame)."""
    row = media_store.get(db, service.get_draft(db, draft_id).id, media_id)
    if row.status != "ready":
        raise UnprocessableError("This upload is not finished yet.")
    headers = {"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff", "Accept-Ranges": "bytes"}
    start, end = 0, row.size_bytes - 1
    partial = False
    if range_ and range_.startswith("bytes="):
        first, _, last = range_[6:].split(",")[0].strip().partition("-")
        try:
            if first:
                start, end = int(first), (int(last) if last else row.size_bytes - 1)
            elif last:
                start, end = max(0, row.size_bytes - int(last)), row.size_bytes - 1
            partial = True
        except ValueError:
            partial = False
        # At most one stored part per answer: the browser asks for the next range itself.
        end = min(end, row.size_bytes - 1, start + media_store.CHUNK_BYTES - 1)
        if partial and (start > end or start >= row.size_bytes):
            return Response(status_code=416, headers={"Content-Range": f"bytes */{row.size_bytes}"})
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{row.size_bytes}"
    data = media_store.ChunkReader(db, row).read(start, end - start + 1)
    return Response(content=data, status_code=206 if partial else 200, media_type=row.content_type, headers=headers)


@router.post("/drafts/{draft_id}/meta-preview", response_model=s.MetaPreviewOut, dependencies=[require("ads:manage")])
def preview_on_meta(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, position: int = Query(default=1, ge=1, le=4)):
    """Upload the draft's media to the ad account (reused at publish) and return Meta's own previews for Feed, Stories and
    Reels on Facebook and Instagram. Audited; refused for demo workspaces and by the write policy like any Meta write."""
    out = meta_preview.preview_on_meta(db, _settings(request), draft_id, position=position, transport=_meta_transport(request), actor=_actor(ctx))
    return commit(db, out)


# ------------------------------------------------------------------------------------------------ live
def _actor(ctx) -> controls.Actor:
    return controls.Actor(ctx.member_id, name=getattr(ctx, "member_name", None))


@router.post("/drafts/{draft_id}/publish", response_model=s.DraftOut, dependencies=[require("ads:manage")])
def publish_draft(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, idempotency_key: IdempotencyKey = None,
                  body: Annotated[s.PublishIn | None, Body()] = None):
    draft = service.publish_live(db, _settings(request), draft_id, instagram_account_id=body.instagram_account_id if body else None,
                                 transport=_meta_transport(request), idempotency_key=idempotency_key, actor=_actor(ctx))
    return commit(db, _draft_out(request, db, ctx, draft))


@router.patch("/drafts/{draft_id}/business-campaign", response_model=s.DraftOut, dependencies=[require("ads:manage")])
def update_business_campaign(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, body: s.BusinessDraftUpdateIn,
                             idempotency_key: IdempotencyKey = None):
    draft = service.update_business_draft(db, _settings(request), draft_id, name=body.name, daily_budget=body.daily_budget, pause=body.pause,
                                          confirm_daily_budget=body.confirm_daily_budget,
                                          transport=_meta_transport(request), idempotency_key=idempotency_key, actor=_actor(ctx))
    return commit(db, _draft_out(request, db, ctx, draft))


@router.post("/drafts/{draft_id}/edits", response_model=s.DraftOut, dependencies=[require("ads:manage")])
def edit_live_draft(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, body: s.EditIn, idempotency_key: IdempotencyKey = None):
    """P1-13: one journalled change to the published ad set or ad. A change Meta refuses leaves NADIA unchanged; an
    unconfirmed one is reported as such and never resent."""
    out = edits.edit_live(db, _settings(request), draft_id, obj=body.object, field=body.field, value=body.value,
                          transport=_meta_transport(request), idempotency_key=idempotency_key, actor=_actor(ctx))
    return commit(db, _draft_out(request, db, ctx, out.draft))


@router.post("/drafts/{draft_id}/copies", response_model=s.DraftOut, dependencies=[require("ads:manage")])
def copy_live_draft(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, idempotency_key: IdempotencyKey = None):
    """P1-13: a deep copy on Meta, always PAUSED, tracked as a new Ad Studio draft linked to the copied ids. Returns the
    new draft (or the source when the copy was not confirmed)."""
    out = copies.copy_live(db, _settings(request), draft_id, transport=_meta_transport(request), idempotency_key=idempotency_key,
                           actor=_actor(ctx))
    return commit(db, _draft_out(request, db, ctx, out.draft))


@router.post("/drafts/{draft_id}/activate", response_model=s.DraftOut, dependencies=[require("ads:manage")])
def activate_draft(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, body: Annotated[s.ActivateIn, Body()],
                   idempotency_key: IdempotencyKey = None):
    draft = service.activate(db, _settings(request), draft_id, confirm_daily_budget=body.confirm_daily_budget, transport=_meta_transport(request),
                             idempotency_key=idempotency_key, actor=_actor(ctx))
    return commit(db, _draft_out(request, db, ctx, draft))


@router.post("/drafts/{draft_id}/delivery", response_model=s.DraftOut, dependencies=[require("ads:manage")])
def set_delivery(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, body: s.DeliveryIn, idempotency_key: IdempotencyKey = None):
    """P0-1: pause (safety action) or resume (spends money: confirm the daily budget) on Meta. The result is what Meta
    confirmed; an unconfirmed change is reported as such and never resent."""
    out = controls.set_delivery(db, _settings(request), draft_id, status=body.status, confirm_daily_budget=body.confirm_daily_budget,
                                transport=_meta_transport(request), idempotency_key=idempotency_key, actor=_actor(ctx))
    return commit(db, _draft_out(request, db, ctx, out.draft))


@router.get("/drafts/{draft_id}/eligibility")
def draft_eligibility(request: Request, db: DB, ctx: Ctx, draft_id: DraftId,
                      action: Annotated[Literal["publish", "activate", "resume", "budget_increase", "pause"], Query()] = "activate",
                      daily_budget: Annotated[float | None, Query(alias="dailyBudget", gt=0)] = None):
    """Read-only: reads the ad account from Meta (GET only). Unknown information is reported as unknown, never healthy."""
    draft = service.get_draft(db, draft_id)
    return ads_eligibility.evaluate(db, _settings(request), draft, workspace_id=ctx.workspace_id, action=action, daily_budget=daily_budget,
                                    transport=_meta_transport(request)).as_dict()


@router.post("/drafts/{draft_id}/duplicate", response_model=s.DraftOut, status_code=status.HTTP_201_CREATED, dependencies=[require("write")])
def duplicate_draft(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, body: Annotated[s.DuplicateIn | None, Body()] = None):
    draft = controls.duplicate_draft(db, _studio_settings(request, db, ctx), draft_id, member_id=ctx.member_id, campaign_id=body.campaign_id if body else None)
    return commit(db, _draft_out(request, db, ctx, draft))


@router.post("/drafts/{draft_id}/special-ad-category", response_model=s.DraftOut, dependencies=[require("ads:manage")])
def declare_special_category(request: Request, db: DB, ctx: Ctx, draft_id: DraftId, body: s.SpecialCategoryIn):
    draft = controls.declare_special_category(db, _studio_settings(request, db, ctx), draft_id, categories=body.categories, statement=body.statement,
                                              member_id=ctx.member_id, member_name=_member_name(db, ctx))
    return commit(db, _draft_out(request, db, ctx, draft))


def _member_name(db, ctx) -> str:
    return service.member_names(db, {ctx.member_id}).get(ctx.member_id) or "An Admin"


# ------------------------------------------------------------------------------------------------ operations (P0-2)
@router.get("/operations")
def list_operations(db: DB, draft_id: Annotated[str | None, Query(alias="draftId", max_length=64)] = None,
                    state: Annotated[str | None, Query(max_length=32)] = None, limit: Annotated[int, Query(ge=1, le=200)] = 50):
    rows = ads_operations.list_operations(db, draft_id=draft_id, state=state, limit=limit)
    names = service.member_names(db, {r.initiated_by_member_id for r in rows if r.initiated_by_member_id})
    return [ads_operations.operation_out(r, names) for r in rows]


@router.get("/operations/{operation_id}")
def get_operation(db: DB, operation_id: OperationId):
    op = ads_operations.get_operation(db, operation_id)
    return ads_operations.operation_out(op, service.member_names(db, {op.initiated_by_member_id} if op.initiated_by_member_id else set()))


@router.post("/operations/{operation_id}/reconcile", dependencies=[require("ads:manage")])
def reconcile_operation(request: Request, db: DB, operation_id: OperationId):
    """Read-only: looks the outcome up at Meta. Never creates, activates, pauses or resends anything."""
    outcome = ads_operations.reconcile(db, _settings(request), operation_id, transport=_meta_transport(request), trigger="manual")
    op = ads_operations.get_operation(db, operation_id)
    return commit(db, {"decided": outcome.decided, "message": outcome.message, "operation": ads_operations.operation_out(op)})


@router.post("/operations/{operation_id}/resolve", dependencies=[require("ads:manage")])
def resolve_operation(request: Request, db: DB, ctx: Ctx, operation_id: OperationId, body: s.ResolveOperationIn):
    op = ads_operations.resolve_manually(db, operation_id, member_id=ctx.member_id, member_name=_member_name(db, ctx), outcome=body.outcome,
                                         statement=body.statement, provider_ids=body.provider_ids, settings=_settings(request),
                                         transport=_meta_transport(request), external=body.external)
    return commit(db, ads_operations.operation_out(op))


# ------------------------------------------------------------------------------------------------ external campaigns (B3)
@router.get("/external-control")
def get_external_control(db: DB, ctx: Ctx):
    return {"externalAdsControl": write_policy.external_control(db, ctx.workspace_id), "canChange": ctx.role == "Owner"}


@router.put("/external-control", dependencies=[require("ads:manage")])
def put_external_control(db: DB, ctx: Ctx, body: s.ExternalAdsControlIn):
    value = write_policy.set_external_control(db, workspace_id=ctx.workspace_id, member_id=ctx.member_id, role=ctx.role,
                                              value=body.external_ads_control)
    return commit(db, {"externalAdsControl": value, "canChange": True})


# ------------------------------------------------------------------------------------------------ outstanding balance
@router.get("/account-balance", response_model=s.AdAccountBalanceOut)
def account_balance(request: Request, db: DB, ctx: Ctx):
    """Read-only (GET on Meta): the selected ad account's amount due, NADIA's GST estimate and the total. Meta unreadable
    ⇒ ``available: false`` with a reason, never 0. A demonstration workspace gets sample figures (``sample: true``)."""
    return ads_balance.account_balance(db, _settings(request), workspace_id=ctx.workspace_id, transport=_meta_transport(request))


# ------------------------------------------------------------------------------------------------ spending policy (D-11)
@router.get("/spending-policy")
def get_spending_policy(db: DB):
    row = ads_eligibility.spending_policy(db)
    return ads_eligibility.policy_out(row, service.member_names(db, {row.updated_by_member_id} if row is not None and row.updated_by_member_id else set()))


@router.put("/spending-policy", dependencies=[require("ads:manage")])
def put_spending_policy(db: DB, ctx: Ctx, body: s.SpendingPolicyIn):
    row = ads_eligibility.set_spending_policy(db, workspace_id=ctx.workspace_id, member_id=ctx.member_id,
                                             max_daily_budget=body.max_daily_budget, note=body.note)
    return commit(db, ads_eligibility.policy_out(row, service.member_names(db, {ctx.member_id})))


@router.get("/interests", response_model=s.InterestSearchOut)
def interest_search(request: Request, db: DB, ctx: Ctx, q: str = Query(..., max_length=100),
                    kind: Literal["interests", "behaviors"] = "interests"):
    """P1-10: Meta's interest/behaviour search for this workspace's own connection (a read)."""
    return audience.search(db, _settings(request), ctx.workspace_id, q=q, kind=kind, transport=_meta_transport(request))


@router.get("/drafts/{draft_id}/estimate", response_model=s.AudienceEstimateOut)
def draft_estimate(request: Request, db: DB, draft_id: DraftId):
    """P1-10: Meta's delivery estimate for the draft's targeting, or unavailable."""
    return audience.estimate(db, _settings(request), service.get_draft(db, draft_id), transport=_meta_transport(request))


@router.get("/drafts/{draft_id}/preview", response_model=s.PreviewOut)
def draft_preview(request: Request, db: DB, draft_id: DraftId, platform: Literal["facebook", "instagram"] = "facebook",
                  format: Literal["feed", "story", "reels"] = "feed"):  # noqa: A002 — the plan's query name
    """P1-12: Meta's preview of a published ad (a read), or a mock-up labelled "Not a Meta preview"."""
    return previews.preview(db, _settings(request), service.get_draft(db, draft_id), platform=platform, fmt=format,
                            transport=_meta_transport(request))


@router.get("/drafts/{draft_id}/insights", response_model=s.DraftInsightsOut)
def draft_insights(request: Request, db: DB, draft_id: DraftId):
    return service.insights(db, _settings(request), draft_id, transport=_meta_transport(request))
