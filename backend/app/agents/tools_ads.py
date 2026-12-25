"""Ads tools for the Phase 1 ads agents (``ads_watchdog``, ``campaign_planner``, ``creative_studio``).

* ``pause_ad`` / ``resume_ad`` / ``change_budget`` — Meta Marketing API writes through Ad Studio's ``MetaStudioClient``
  (token in the ``Authorization`` header, errors cleaned of tokens). All three move money, so ``requires_approval=True``
  at every autonomy level. Without ``META_ADS_ACCESS_TOKEN``, or when the token was not granted ``ads_management``
  (checked live with ``GET /me/permissions`` before any write), they refuse with a ``not_configured`` message.
  Undo: ``pause_ad`` ↔ ``resume_ad``; ``change_budget`` restores the previous daily budget stored in the action's undo
  record (and refuses if someone changed the budget in between).
* ``create_campaign_draft`` — a NADIA campaign in ``draft`` status plus an Ad Studio **dry-run** draft linked to it
  (``platform``, ``campaignId``). Nothing is sent to Meta. Undo deletes both while they are still drafts.
* ``add_draft_variant`` — appends an ad-copy variant to an Ad Studio draft (``copy["variants"]``, an A/B candidate; the
  draft's own copy and payload are unchanged, so a live ad is never edited), checked against the locked creative rules
  (approved CTAs, banned phrases). Undo removes it.

* ``launch_campaign_draft`` (owner: ``ad_launcher``, since 2026-12-25) — publishes an Ad Studio draft a person approved
  to Meta through the same path as the Ad Studio's own Publish button (``studio.publish_live``), so every object is
  created PAUSED; nothing spends until someone activates it in the Ad Studio. Always needs approval (it can lead to
  spend), checks ``ads_management`` live first and has no undo (a published ad is kept as a record; pause it instead).

Tests swap ``META_TRANSPORT`` for an ``httpx.MockTransport`` (the fake Meta of ``tests/test_ads_studio_rules.py``).
"""

from __future__ import annotations

import secrets
from datetime import date
from typing import Any

import httpx
from sqlalchemy import select

from app.core.errors import ApiError, ConflictError
from app.models import AdsOptimization, AdsStudioDraft, Campaign, InstagramAccount, TeamMember
from app.services.ads.studio import rules
from app.services.ads.studio.meta import MetaConfig, MetaPublishError, MetaStudioClient

from .base import AgentContext
from .tools import Tool, ToolError, register

# Tests replace this with an httpx.MockTransport (never real Meta).
META_TRANSPORT: httpx.BaseTransport | None = None
ADS_SCOPE = "ads_management"
MAX_BUDGET_CHANGE_PCT = 20.0  # hard ceiling, whatever the limits say (plan: ±20% a day)
PLATFORMS = ("facebook", "instagram", "both")


# ------------------------------------------------------------------------------------------------ helpers
def _num(value: Any, field: str) -> float:
    try:
        return float(str(value).replace(",", "").replace("₹", "").strip())
    except (TypeError, ValueError):
        raise ToolError(f"{field} must be a number.") from None


def _missing_meta(ctx: AgentContext) -> str | None:
    from .sources import meta_ads_settings

    scoped, detail = meta_ads_settings(ctx.db, ctx.settings, ctx.workspace_id, publish=True)
    return None if scoped is not None and scoped.meta_ads_access_token is not None else detail


def _client(ctx: AgentContext) -> MetaStudioClient:
    from .sources import meta_ads_settings

    scoped, detail = meta_ads_settings(ctx.db, ctx.settings, ctx.workspace_id, publish=True)
    if scoped is None or scoped.meta_ads_access_token is None:
        raise ToolError(f"not_configured: {detail}. Connect an ad account with the ads_management permission.")
    cfg = MetaConfig(token=scoped.meta_ads_access_token.get_secret_value(), api_version=scoped.meta_ads_api_version,
                     account_id=scoped.meta_ads_publish_account_id or "0", page_id=scoped.meta_ads_page_id or "",
                     timeout=scoped.meta_ads_http_timeout_seconds)
    return MetaStudioClient(cfg, transport=META_TRANSPORT)


def _meta(call):
    try:
        return call()
    except MetaPublishError as exc:
        raise ToolError(exc.safe_message) from None


def _require_ads_management(client: MetaStudioClient) -> None:
    data = _meta(lambda: client._request("GET", "/me/permissions"))
    granted = {str(p.get("permission")) for p in data.get("data") or [] if isinstance(p, dict) and p.get("status") == "granted"}
    if ADS_SCOPE not in granted:
        raise ToolError("not_configured: the Meta token was not granted the ads_management permission, so NADIA cannot pause ads or "
                        "change budgets. Create a token with ads_management (System User) and update backend/.env.")


def _ad_id(payload: dict[str, Any]) -> str:
    ad_id = str(payload.get("adId") or "").strip()
    if not ad_id or not ad_id.replace("_", "").isalnum():
        raise ToolError("The action has no valid Meta ad id.")
    return ad_id


def _set_ad_status(ctx: AgentContext, ad_id: str, status: str) -> None:
    with _client(ctx) as client:
        _require_ads_management(client)
        _meta(lambda: client.set_status(ad_id, status))


def _meta_dry_run(ctx: AgentContext, what: str) -> dict[str, Any]:
    missing = _missing_meta(ctx)
    return {"wouldCall": what, "configured": missing is None, "notConfigured": missing,
            "note": "Needs a Meta token with ads_management; checked with GET /me/permissions before the change."}


# ------------------------------------------------------------------------------------- pause / resume
def pause_ad_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    ad_id = _ad_id(payload)
    _set_ad_status(ctx, ad_id, "PAUSED")
    return {"adId": ad_id, "status": "PAUSED", "undo": {"adId": ad_id, "restoreStatus": "ACTIVE"}}


def resume_ad_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    ad_id = _ad_id(payload)
    _set_ad_status(ctx, ad_id, "ACTIVE")
    return {"adId": ad_id, "status": "ACTIVE", "undo": {"adId": ad_id, "restoreStatus": "PAUSED"}}


def _undo_status(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    ad_id = str((undo or {}).get("adId") or payload.get("adId") or "")
    status = (undo or {}).get("restoreStatus")
    if not ad_id or status not in ("ACTIVE", "PAUSED"):
        raise ConflictError("This action has no undo record.")
    try:
        _set_ad_status(ctx, ad_id, status)
    except ToolError as exc:
        raise ConflictError(str(exc)) from None
    return {"adId": ad_id, "status": status}


# ------------------------------------------------------------------------------------------- budget
def _cap(ctx: AgentContext) -> float:
    try:
        limit = float(ctx.limits.get("max_budget_change_pct") or MAX_BUDGET_CHANGE_PCT)
    except (TypeError, ValueError):
        limit = MAX_BUDGET_CHANGE_PCT
    return max(0.0, min(limit, MAX_BUDGET_CHANGE_PCT))


def _budget_fields(ctx: AgentContext, payload: dict[str, Any]) -> tuple[str, float, float]:
    campaign_id = str(payload.get("campaignId") or "").strip()
    if not campaign_id or not campaign_id.isdigit():
        raise ToolError("The action has no valid Meta campaign id.")
    previous = _num(payload.get("previousDailyBudget"), "previousDailyBudget")
    new = _num(payload.get("newDailyBudget"), "newDailyBudget")
    if previous <= 0 or new <= 0:
        raise ToolError("Daily budgets must be above ₹0.")
    cap = _cap(ctx)
    change = abs(new / previous - 1) * 100
    if change > cap + 0.01:
        raise ToolError(f"A budget change is capped at ±{cap:g}% a day; this one is {change:.1f}%.")
    return campaign_id, round(previous, 2), round(new, 2)


def _adset(client: MetaStudioClient, campaign_id: str) -> dict[str, Any]:
    data = _meta(lambda: client._request("GET", f"/{campaign_id}/adsets", params={"fields": "id,daily_budget", "limit": 1}))
    rows = [r for r in data.get("data") or [] if isinstance(r, dict) and r.get("id")]
    if not rows:
        raise ToolError("Meta returned no ad set for this campaign.")
    if not rows[0].get("daily_budget"):
        raise ToolError("This ad set has no daily budget on Meta (lifetime or campaign budget); change it in Ads Manager.")
    return rows[0]


def _apply_budget(ctx: AgentContext, campaign_id: str, expected: float, new: float) -> dict[str, Any]:
    with _client(ctx) as client:
        _require_ads_management(client)
        adset = _adset(client, campaign_id)
        current = int(adset["daily_budget"]) / 100
        if abs(current - expected) > 0.5:
            raise ToolError(f"The daily budget on Meta is now ₹{current:,.2f}, not ₹{expected:,.2f} as when this was proposed. "
                            "Nothing was changed; the next run will propose again from the new budget.")
        _meta(lambda: client._request("POST", f"/{adset['id']}", json={"daily_budget": int(round(new * 100))}))
    row = ctx.db.scalar(select(AdsOptimization).where(AdsOptimization.campaign_id == campaign_id))
    if row is not None:
        row.daily_budget = str(int(round(new * 100)))  # minor units, as Meta returns them
    return {"adSetId": str(adset["id"]), "before": current}


def change_budget_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    campaign_id, previous, new = _budget_fields(ctx, payload)
    out = _apply_budget(ctx, campaign_id, previous, new)
    return {"campaignId": campaign_id, "adSetId": out["adSetId"], "previousDailyBudget": previous, "newDailyBudget": new,
            "undo": {"campaignId": campaign_id, "adSetId": out["adSetId"], "previousDailyBudget": previous, "appliedDailyBudget": new}}


def change_budget_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    campaign_id, previous, new = _budget_fields(ctx, payload)
    return {**_meta_dry_run(ctx, f"POST /<ad set of campaign {campaign_id}> daily_budget={int(round(new * 100))}"),
            "previousDailyBudget": previous, "newDailyBudget": new}


def change_budget_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    undo = undo or {}
    if not undo.get("campaignId") or not undo.get("previousDailyBudget"):
        raise ConflictError("This budget change has no stored previous budget, so it cannot be undone here.")
    try:
        # Restoring is not limited by the ±20% cap: it puts back exactly what was there before.
        _apply_budget(ctx, str(undo["campaignId"]), float(undo["appliedDailyBudget"]), float(undo["previousDailyBudget"]))
    except ToolError as exc:
        raise ConflictError(str(exc)) from None
    return {"campaignId": undo["campaignId"], "restoredDailyBudget": undo["previousDailyBudget"]}


# ------------------------------------------------------------------------------------ campaign draft
def _districts(value: Any) -> list[str]:
    items = value if isinstance(value, list) else str(value or "").split(",")
    out = list(dict.fromkeys(" ".join(str(d).split()) for d in items if str(d).strip()))
    if not out:
        raise ToolError("Choose at least one district.")
    return out[:40]


def _iso_date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ToolError(f"{field} must be a date (YYYY-MM-DD).") from None


def _draft_fields(payload: dict[str, Any]) -> dict[str, Any]:
    platform = str(payload.get("platform") or "").lower()
    if platform not in PLATFORMS:
        raise ToolError("Platform must be facebook, instagram or both.")
    daily = _num(payload.get("dailyBudget"), "dailyBudget")
    if not 50 <= daily <= 1_000_000:
        raise ToolError("The daily budget must be between ₹50 and ₹10,00,000.")
    start, end = _iso_date(payload.get("startDate"), "startDate"), _iso_date(payload.get("endDate"), "endDate")
    if end < start:
        raise ToolError("endDate must be on or after startDate.")
    lead_goal = int(_num(payload.get("leadGoal") or 0, "leadGoal"))
    name = " ".join(str(payload.get("name") or "").split())[:200]
    if len(name) < 3:
        raise ToolError("The campaign needs a name of at least 3 characters.")
    angle = payload.get("angle") if payload.get("angle") in rules.APPROVED_ANGLES else "general_opportunity"
    caption = int(payload.get("captionIndex") or 1)
    if not 1 <= caption <= len(rules.LOCKED_CAPTIONS):
        caption = 1
    return {"platform": platform, "dailyBudget": round(daily, 2), "start": start, "end": end, "leadGoal": max(0, lead_goal), "name": name,
            "districts": _districts(payload.get("districts")), "angle": angle, "captionIndex": caption,
            "expectedCpl": payload.get("expectedCpl")}


def _instagram_account(ctx: AgentContext, platform: str, wanted: Any) -> str | None:
    if platform == "facebook":
        return None
    rows = list(ctx.db.scalars(select(InstagramAccount).order_by(InstagramAccount.id)))
    connected = [a for a in rows if getattr(a.status, "value", a.status) == "connected"]
    if wanted:
        match = next((a for a in connected if a.id == wanted), None)
        if match is not None:
            return match.id
    if not connected:
        raise ToolError("An Instagram or Facebook + Instagram campaign needs a connected Instagram account. Connect one, or edit the "
                        "platform to facebook.")
    return connected[0].id


def create_campaign_draft_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    f = _draft_fields(payload)
    days = (f["end"] - f["start"]).days + 1
    return {"wouldCreate": ["campaign (draft)", "Ad Studio draft (dry run)"], "platform": f["platform"], "districts": f["districts"],
            "dailyBudget": f["dailyBudget"], "days": days, "totalBudget": round(f["dailyBudget"] * days), "publishes": False}


def create_campaign_draft_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.ads.studio import service as studio
    from app.services.common import next_position_first
    from app.services.core import _next_campaign_code

    f = _draft_fields(payload)
    days = (f["end"] - f["start"]).days + 1
    account_id = _instagram_account(ctx, f["platform"], payload.get("accountId"))
    member = ctx.db.get(TeamMember, ctx.member_id) if ctx.member_id else None
    campaign = Campaign(
        id=f"cmp-{secrets.token_hex(4)}", code=_next_campaign_code(ctx.db), name=f["name"], objective="Lead Generation", focus="Lead Generation",
        status="draft", start_date=f["start"], end_date=f["end"], platform=f["platform"], account_id=account_id, creatives_count=0,
        creatives_note="Draft from the Campaign planner agent", owner=member.name if member else "Campaign planner agent",
        budget_inr=int(round(f["dailyBudget"] * days)), lead_goal=f["leadGoal"] or None, primary_age_group=None,
        target_regions=f["districts"], hashtags=[], health=None, position=next_position_first(ctx.db, Campaign.position),
    )
    ctx.db.add(campaign)
    ctx.db.flush()
    copy = {**rules.caption_to_copy(f["captionIndex"]), "source": "locked_caption"}
    expected = payload.get("expectedCpl")
    try:
        draft = studio.create_draft(
            ctx.db, ctx.settings, member_id=member.id if member else None,  # type: ignore[arg-type]
            brief={"objective": "leads", "angle": f["angle"], "language": "hindi"}, copy=copy,
            targeting_in={"districts": f["districts"], "village_codes": [], "age_min": 21, "age_max": 50, "gender": "all",
                          "daily_budget": f["dailyBudget"], "schedule_days": days, "placements": "advantage"},
            destination={"type": "website", "url": rules.DEFAULT_DESTINATION_URL},
            target_cpa=float(expected) if isinstance(expected, (int, float)) else None, platform=f["platform"], campaign_id=campaign.id)
    except ApiError as exc:
        raise ToolError(exc.message if hasattr(exc, "message") else str(exc)) from None
    return {"campaignId": campaign.id, "campaignCode": campaign.code, "draftId": draft.id, "href": f"/campaigns/{campaign.id}",
            "draftHref": f"/campaigns/new?draft={draft.id}", "mode": "dry_run", "publishes": False,
            "unresolvedDistricts": draft.targeting.get("unresolved_districts") or [],
            "undo": {"campaignId": campaign.id, "draftId": draft.id}}


def create_campaign_draft_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    undo = undo or {}
    removed: list[str] = []
    draft = ctx.db.get(AdsStudioDraft, undo.get("draftId")) if undo.get("draftId") else None
    if draft is not None:
        if draft.mode == "live":
            raise ConflictError("The Ad Studio draft was published to Meta since; it is kept as a record and cannot be undone here.")
        campaign = ctx.db.get(Campaign, draft.campaign_id) if draft.campaign_id else None
        if campaign is not None and campaign.studio_draft_id == draft.id:
            campaign.studio_draft_id = None
            ctx.db.flush()
        ctx.db.delete(draft)
        removed.append("draft")
    campaign = ctx.db.get(Campaign, undo.get("campaignId")) if undo.get("campaignId") else None
    if campaign is not None:
        if getattr(campaign.status, "value", campaign.status) != "draft":
            raise ConflictError("The campaign is no longer a draft, so it is kept.")
        ctx.db.delete(campaign)
        removed.append("campaign")
    ctx.db.flush()
    return {"removed": removed}


# -------------------------------------------------------------------------------------- draft variant
VARIANT_TEXT_FIELDS = ("headline_line1", "headline_line2", "subheading", "primary_text", "description")
STUDIO_ANGLE = {"community_women": "women_first"}  # creative_studio angle → Ad Studio angle (others: general_opportunity)


def _variant(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    draft_id = str(payload.get("draftId") or "")
    if not draft_id.startswith("ads_"):
        raise ToolError("The action has no Ad Studio draft id.")
    headline = " ".join(str(payload.get("headline") or "").split())
    primary = " ".join(str(payload.get("primaryText") or "").split())
    if not headline or not primary:
        raise ToolError("A variant needs a headline and a primary text.")
    variant = {
        "headline_line1": headline[:60], "headline_line2": "", "subheading": " ".join(str(payload.get("subheading") or "").split())[:120],
        "primary_text": primary[:250], "description": " ".join(str(payload.get("description") or "").split())[:80],
        "cta_text": str(payload.get("ctaText") or "").strip(), "headline": headline[:60],
        "angle": STUDIO_ANGLE.get(str(payload.get("angle")), "general_opportunity"), "bullets": [],
    }
    report = rules.check_copy(variant)
    if not report.ok:
        raise ToolError("The variant breaks the Ad Studio rules: " + " ".join(report.violations))
    variant["cta"] = rules.CTA_TO_META_TYPE[variant["cta_text"]]
    variant["creative_angle"] = payload.get("angle")
    variant["language"] = payload.get("language")
    variant["template_id"] = payload.get("templateId")
    return draft_id, variant


def add_draft_variant_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    draft_id, variant = _variant(payload)
    return {"draftId": draft_id, "wouldAdd": variant, "guardrails": "ok"}


def add_draft_variant_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    draft_id, variant = _variant(payload)
    draft = ctx.db.get(AdsStudioDraft, draft_id)
    if draft is None:
        raise ToolError("That Ad Studio draft no longer exists.")
    variant_id = f"var_{secrets.token_hex(5)}"
    variants = [v for v in (draft.copy or {}).get("variants") or [] if isinstance(v, dict)]
    if any(v.get("primary_text") == variant["primary_text"] and v.get("headline") == variant["headline"] for v in variants):
        raise ToolError("This draft already has the same variant.")
    variants.append({**variant, "id": variant_id, "source": "agent:creative_studio", "added_at": ctx.now.isoformat()})
    draft.copy = {**(draft.copy or {}), "variants": variants}  # new dict → JSONB change is detected
    ctx.db.flush()
    return {"draftId": draft.id, "variantId": variant_id, "variants": len(variants), "href": f"/campaigns/new?draft={draft.id}",
            "note": ("Saved as an A/B candidate; the ad already on Meta is unchanged." if draft.mode == "live"
                     else "Saved on the draft as an A/B candidate; nothing was published."),
            "undo": {"draftId": draft.id, "variantId": variant_id}}


def add_draft_variant_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    draft = ctx.db.get(AdsStudioDraft, (undo or {}).get("draftId"))
    if draft is None:
        return {"removed": False, "note": "The draft no longer exists."}
    variants = [v for v in (draft.copy or {}).get("variants") or [] if isinstance(v, dict) and v.get("id") != undo.get("variantId")]
    draft.copy = {**(draft.copy or {}), "variants": variants}
    ctx.db.flush()
    return {"removed": True, "variants": len(variants)}


# -------------------------------------------------------------------------------------- launch (ad_launcher)
def _launch_draft(ctx: AgentContext, payload: dict[str, Any]) -> AdsStudioDraft:
    draft_id = str(payload.get("draftId") or "")
    if not draft_id.startswith("ads_"):
        raise ToolError("The action has no Ad Studio draft id.")
    draft = ctx.db.get(AdsStudioDraft, draft_id)
    if draft is None:
        raise ToolError("The Ad Studio draft no longer exists.")
    if draft.mode == "live":
        raise ConflictError("This draft was already published to Meta (paused).")
    return draft


def launch_campaign_draft_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    draft = _launch_draft(ctx, payload)
    return {"wouldPublish": ["campaign", "ad set", "creative", "ad"], "status": "PAUSED", "draftId": draft.id,
            "dailyBudget": (draft.targeting or {}).get("daily_budget"), "meta": _missing_meta(ctx) or "ready"}


def launch_campaign_draft_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.ads.studio import service as studio

    draft = _launch_draft(ctx, payload)
    with _client(ctx) as client:
        _require_ads_management(client)
    try:
        published = studio.publish_live(ctx.db, ctx.settings, draft.id, transport=META_TRANSPORT)
    except MetaPublishError as exc:
        raise ToolError(exc.safe_message) from None
    except ApiError as exc:
        raise ToolError(exc.message if hasattr(exc, "message") else str(exc)) from None
    return {"draftId": published.id, "campaignId": published.campaign_id, "metaIds": dict(published.meta_ids or {}),
            "status": "PAUSED", "href": f"/campaigns/new?draft={published.id}", "spends": False}


# ---------------------------------------------------------------------------------------- register
register(Tool(
    name="pause_ad", risk="medium", permission="ads:manage", requires_approval=True,
    description="Pause one Meta ad (Marketing API). Needs a token with ads_management. Undo resumes it.",
    run=pause_ad_run, dry_run=lambda ctx, p: {**_meta_dry_run(ctx, f"POST /{_ad_id(p)} status=PAUSED")}, undo=_undo_status,
))
register(Tool(
    name="resume_ad", risk="medium", permission="ads:manage", requires_approval=True,
    description="Resume (set ACTIVE) one Meta ad. Needs a token with ads_management. Undo pauses it again.",
    run=resume_ad_run, dry_run=lambda ctx, p: {**_meta_dry_run(ctx, f"POST /{_ad_id(p)} status=ACTIVE")}, undo=_undo_status,
))
register(Tool(
    name="change_budget", risk="high", permission="ads:manage", requires_approval=True,
    description="Change an ad set's daily budget by at most ±20% a day. Needs ads_management. Undo restores the previous budget.",
    run=change_budget_run, dry_run=change_budget_dry_run, undo=change_budget_undo, editable_fields=("newDailyBudget",),
))
register(Tool(
    name="create_campaign_draft", risk="low", permission="write", requires_approval=False,
    description="Create a draft campaign and a dry-run Ad Studio draft (nothing is published). Undo deletes both while they are drafts.",
    run=create_campaign_draft_run, dry_run=create_campaign_draft_dry_run, undo=create_campaign_draft_undo,
    editable_fields=("name", "platform", "districts", "dailyBudget", "startDate", "endDate", "leadGoal"),
))
register(Tool(
    name="add_draft_variant", risk="low", permission="write", requires_approval=False,
    description="Add an ad-copy variant (inside the Ad Studio guardrails) to an Ad Studio draft. Undo removes it.",
    run=add_draft_variant_run, dry_run=add_draft_variant_dry_run, undo=add_draft_variant_undo,
    editable_fields=("headline", "primaryText", "description"),
))
register(Tool(
    name="launch_campaign_draft", risk="high", permission="ads:manage", requires_approval=True,
    description=("Publish an approved Ad Studio draft to Meta (campaign, ad set, creative, ad), all PAUSED: nothing spends until "
                 "someone activates it. Needs ads_management. No undo: pause or delete it in Ads Manager."),
    run=launch_campaign_draft_run, dry_run=launch_campaign_draft_dry_run,
))
