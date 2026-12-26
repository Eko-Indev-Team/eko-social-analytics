"""Workspace, accounts, campaigns, content, leads, audience and dashboard routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Body, Header, Path, Query, Request, Response, status

from pydantic import Field

from app.api.deps import DB, Ctx, commit, require
from app.schemas import core as s
from app.schemas.base import ApiModel, JsonDoc
from app.schemas.inputs import CampaignCreateIn, CampaignPatchIn, LeadCreateIn, LeadPatchIn
from app.services import core as svc
from app.services import engagement as eng
from app.services import unified as uni
from app.services.ads.signups import signups_configured
from app.services import content_live
from app.services import dashboard_live as dash_live
from app.services.common import require_demo_view
from app.core.errors import UnprocessableError
from app.schemas import dashboard as ds
from app.schemas.audience_live import LiveAudienceOut
from app.services import audience_live as live_audience_svc
from app.schemas import synced as ss
from app.schemas import unified as us

def IdPath():  # noqa: N802 - a fresh Path() per parameter (FastAPI binds a FieldInfo to one parameter)
    return Path(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.\-]+$")

CampaignStatus = Literal["active", "paused", "completed", "scheduled", "draft"]
Objective = Literal["Lead Generation", "Awareness", "Engagement"]
LeadStatus = Literal["new", "contacted", "qualified", "converted", "lost"]
ContentType = Literal["reel", "post", "carousel", "story"]
AccountStatus = Literal["connected", "action_required", "expired", "syncing"]
PlatformFilter = Literal["all", "facebook", "instagram", "both"]
def Search():  # noqa: N802
    return Query(default=None, min_length=1, max_length=100, description="Case-insensitive text search")

workspace = APIRouter(tags=["workspace"])
accounts = APIRouter(prefix="/accounts", tags=["instagram accounts"])
campaigns = APIRouter(prefix="/campaigns", tags=["campaigns"])
content = APIRouter(prefix="/content", tags=["content"])
leads = APIRouter(prefix="/leads", tags=["leads"])
audience = APIRouter(prefix="/audience", tags=["audience"])
dashboard = APIRouter(prefix="/dashboard", tags=["dashboard"])
meta = APIRouter(prefix="/meta", tags=["instagram accounts"])


# --- workspace ------------------------------------------------------------------------------
@workspace.get("/workspace", response_model=s.WorkspaceOut, summary="The signed-in member's current workspace")
def get_workspace(db: DB):
    return svc.workspace_out(db)


@workspace.get("/workspace/members", response_model=list[s.TeamMemberOut])
def list_members(db: DB):
    return svc.list_members(db)


@workspace.get("/me", response_model=s.TeamMemberOut, summary="The signed-in workspace member")
def me(db: DB):
    return svc.current_member(db)


# --- accounts (static paths before /{account_id}) ----------------------------------------------
@accounts.get("", response_model=list[s.InstagramAccountOut], summary="Sample Instagram accounts (demo workspace only; empty in a live workspace)")
def list_accounts(db: DB, status_: AccountStatus | None = Query(default=None, alias="status")):
    return svc.list_accounts(db, status_)


@accounts.get("/summary", response_model=JsonDoc)
def accounts_summary(db: DB):
    return svc.accounts_summary(db)


@accounts.get("/sync-logs", response_model=list[s.SyncLogOut], summary="Sync audit log for all accounts (newest first)")
def all_sync_logs(db: DB, limit: int | None = Query(default=None, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    return svc.sync_logs(db, None, limit=limit, offset=offset)


@accounts.get("/connect/reference", response_model=JsonDoc, summary="Connect-flow reference copy (no OAuth is performed)")
def connect_reference(db: DB):
    return svc.connect_reference(db)


@accounts.get("/{account_id}", response_model=s.InstagramAccountOut)
def get_account(db: DB, account_id: str = IdPath()):
    return svc.account_out(svc.get_account(db, account_id))


@accounts.get("/{account_id}/overview", response_model=s.AccountOverviewOut, summary="Account KPIs for the reporting period")
def account_overview(db: DB, account_id: str = IdPath()):
    return svc.account_overview(db, account_id)


@accounts.get("/{account_id}/trends", response_model=dict[str, list[s.TrendPointOut]], summary="Daily trends, current vs baseline")
def account_trends(db: DB, account_id: str = IdPath()):
    return svc.account_trends(db, account_id)


@accounts.get("/{account_id}/telemetry", response_model=JsonDoc)
def account_telemetry(db: DB, account_id: str = IdPath()):
    return svc.account_telemetry(db, account_id)


@accounts.get("/{account_id}/sync-logs", response_model=list[s.SyncLogOut])
def account_sync_logs(db: DB, account_id: str = IdPath(), limit: int | None = Query(default=None, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    return svc.sync_logs(db, account_id, limit=limit, offset=offset)


@accounts.post("/{account_id}/sync", status_code=status.HTTP_409_CONFLICT,
               summary="Sample accounts cannot sync (409); live connections use POST /connections/sync-all")
def request_sync(db: DB, account_id: str = IdPath(), _perm=require("accounts:manage")):
    svc.request_sync(db, account_id)


@accounts.delete("/{account_id}", status_code=status.HTTP_409_CONFLICT,
                 summary="Sample accounts are not connected (409); live connections disconnect through their own routes")
def disconnect_account(db: DB, account_id: str = IdPath(), _perm=require("accounts:manage")):
    svc.disconnect_account(db, account_id)


@meta.get("/scopes", response_model=list[JsonDoc], summary="Instagram Graph API scope descriptions (sample connect flow, demo workspace only)")
def scope_catalog(db: DB):
    from app.services.common import reference, require_demo_view

    require_demo_view(db, "The sample scope catalog")
    return reference(db, "meta_scope_catalog")


# --- campaigns -------------------------------------------------------------------------------
@campaigns.get("", response_model=list[s.CampaignOut])
def list_campaigns(db: DB, status_: CampaignStatus | None = Query(default=None, alias="status"), objective: Objective | None = None,
                   account_id: str | None = Query(default=None, alias="accountId", max_length=80), q: str | None = Search(),
                   platform: PlatformFilter | None = Query(default=None, description="facebook / instagram also match 'both' campaigns")):
    return svc.list_campaigns(db, status=status_, objective=objective, account_id=account_id, q=q, platform=platform)


@campaigns.post("", response_model=s.CampaignOut, status_code=status.HTTP_201_CREATED,
                summary="Save a draft / scheduled campaign in NADIA (nothing is published to Instagram)")
def create_campaign(db: DB, body: CampaignCreateIn, _perm=require("write")):
    return commit(db, svc.create_campaign(db, body))


@campaigns.get("/{campaign_id}", response_model=s.CampaignOut)
def get_campaign(db: DB, campaign_id: str = IdPath()):
    return svc.get_campaign(db, campaign_id)


@campaigns.patch("/{campaign_id}", response_model=s.CampaignOut, summary="Edit fields and/or status (NADIA only)")
def update_campaign(db: DB, body: CampaignPatchIn, campaign_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.update_campaign(db, campaign_id, body))


class MetaStatusIn(ApiModel):
    status: Literal["active", "paused"]
    confirm_daily_budget: float | None = Field(default=None, gt=0)


@campaigns.post("/{campaign_id}/meta-status", response_model=s.CampaignOut, dependencies=[require("ads:manage")],
                summary="Pause / resume the campaign's ad on Meta (provider-backed; resume confirms the daily budget)")
def campaign_meta_status(request: Request, db: DB, ctx: Ctx, body: MetaStatusIn, campaign_id: str = IdPath(),
                         idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)] = None):
    out = svc.meta_status(db, request.app.state.settings, campaign_id, status=body.status, confirm_daily_budget=body.confirm_daily_budget,
                          transport=getattr(request.app.state, "ads_studio_meta_transport", None), idempotency_key=idempotency_key,
                          member_id=ctx.member_id)
    return commit(db, out)


@campaigns.post("/{campaign_id}/duplicate", response_model=s.CampaignOut, status_code=status.HTTP_201_CREATED,
                summary="Copy a campaign as a local draft (its ad is copied as a dry run: nothing is created on Meta)")
def duplicate_campaign(request: Request, db: DB, ctx: Ctx, campaign_id: str = IdPath(), _perm=require("write"),
                       _body: Annotated[dict | None, Body()] = None):
    return commit(db, svc.duplicate_campaign(db, request.app.state.settings, campaign_id, member_id=ctx.member_id))


@campaigns.get("/{campaign_id}/detail", response_model=s.CampaignDetailExtrasOut | None, summary="Detail extras, or null when none exist")
def campaign_detail(db: DB, campaign_id: str = IdPath()):
    return svc.campaign_detail(db, campaign_id)


@campaigns.get("/{campaign_id}/content", response_model=list[s.ContentItemOut])
def campaign_content(db: DB, campaign_id: str = IdPath()):
    return svc.list_campaign_content(db, campaign_id)


@campaigns.get("/{campaign_id}/leads", response_model=list[s.LeadOut])
def campaign_leads(db: DB, campaign_id: str = IdPath()):
    return svc.list_campaign_leads(db, campaign_id)


@campaigns.get("/{campaign_id}/leads/funnel", response_model=s.LeadFunnelOut | None, summary="Lead funnel, or null when not recorded")
def campaign_funnel(db: DB, campaign_id: str = IdPath()):
    return svc.campaign_funnel(db, campaign_id)


# --- content ---------------------------------------------------------------------------------
@content.get("", response_model=list[s.ContentItemOut])
def list_content(db: DB, campaign_id: str | None = Query(default=None, alias="campaignId", max_length=80),
                 type_: ContentType | None = Query(default=None, alias="type"), q: str | None = Search()):
    return svc.list_content(db, campaign_id=campaign_id, type_=type_, q=q)


@content.get("/synced", response_model=ss.SyncedContentPageOut,
             summary="Synced Instagram media and Facebook posts of this workspace (server-side filters, sort and paging)")
def list_synced_content(db: DB, platform: Literal["all", "instagram", "facebook"] = "all", q: str | None = Search(),
                        format_: Literal["reel", "image", "video", "carousel", "story", "post"] | None = Query(default=None, alias="format"),
                        sort: Literal["postedAt", "likes", "comments", "shares", "reach"] = "postedAt",
                        direction: Literal["asc", "desc"] = "desc", page: int = Query(default=1, ge=1, le=10_000),
                        page_size: int = Query(default=24, ge=1, le=100, alias="pageSize")):
    return content_live.list_content(db, platform=platform, q=q, fmt=format_, sort=sort, direction=direction, page=page, page_size=page_size)


@content.get("/synced/{item_id}", response_model=ss.SyncedContentDetailOut,
             summary="One synced Instagram media or Facebook post, with its stored Instagram insight history")
def get_synced_content(db: DB, item_id: str = IdPath()):
    return content_live.get_content(db, item_id)


@content.get("/{content_id}", response_model=s.ContentItemOut)
def get_content(db: DB, content_id: str = IdPath()):
    return svc.get_content(db, content_id)


@content.get("/{content_id}/analytics", response_model=JsonDoc | None, summary="Detailed breakdowns, or null when none exist")
def content_analytics(db: DB, content_id: str = IdPath()):
    return svc.content_analytics(db, content_id)


# --- leads -----------------------------------------------------------------------------------
@leads.get("", response_model=list[s.LeadOut])
def list_leads(db: DB, status_: LeadStatus | None = Query(default=None, alias="status"),
               campaign_id: str | None = Query(default=None, alias="campaignId", max_length=80), q: str | None = Search()):
    return svc.list_leads(db, status=status_, campaign_id=campaign_id, q=q)


@leads.post("", response_model=s.LeadCreateResultOut, status_code=status.HTTP_201_CREATED,
            summary="Create a lead (201), or return the existing lead for the same handle (200, created=false)")
def create_lead(db: DB, body: LeadCreateIn, response: Response, _perm=require("write")):
    result = svc.create_lead(db, body)
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return commit(db, result)


@leads.get("/unified", response_model=us.UnifiedLeadsOut,
           summary="Instagram and Meta lead-form leads in one list, with per-platform counts (ad-lead names need ads:leads)")
def unified_leads(request: Request, db: DB, ctx: Ctx, platform: Literal["all", "facebook", "instagram", "kiosk"] = "all", q: str | None = Search(),
                  status_: LeadStatus | None = Query(default=None, alias="status"),
                  qualification: Literal["qualified", "sbi_strong", "esaf_strong", "esaf_pitch", "needs_info", "not_qualified", "unchecked"] | None = None,
                  origin: Literal["ad_form", "website", "comment", "dm", "other"] | None = None,
                  page: int = Query(default=1, ge=1, le=10_000), page_size: int = Query(default=50, alias="pageSize", ge=1, le=200)):
    return uni.unified_leads(db, ctx, platform=platform, q=q, status=status_, qualification=qualification, origin=origin, page=page,
                             page_size=page_size, kiosk_configured=signups_configured(request.app.state.settings))


@leads.get("/summary", response_model=s.LeadPipelineSummaryOut)
def lead_summary(db: DB):
    return svc.lead_summary(db)


@leads.patch("/{lead_id}", response_model=s.LeadOut, summary="Update status and/or editable details (notes, name, location, phone)")
def update_lead(db: DB, body: LeadPatchIn, lead_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.update_lead(db, lead_id, body))


# --- audience / dashboard --------------------------------------------------------------------
@audience.get("/summary", response_model=s.AudienceSummaryOut)
def audience_summary(db: DB):
    return svc.audience_summary(db)


@audience.get("/live", response_model=LiveAudienceOut, summary="Live followers per connected Instagram account (synced data only)")
def audience_live(db: DB, days: int = Query(28)):
    return live_audience_svc.live_audience(db, days=_days(days))


@audience.get("/intelligence", response_model=JsonDoc)
def audience_intelligence(db: DB):
    return svc.audience_intelligence(db)


@dashboard.get("/summary", response_model=us.DashboardSummaryOut, deprecated=True,
               summary="Deprecated (demo dataset only): sample KPIs. A live workspace gets 409 data_unavailable; use /dashboard/metrics")
def dashboard_summary(db: DB, platform: Literal["all", "facebook", "instagram"] = "all"):
    # Its live definitions summed reach across sources and days, treated views as impressions and zero-filled ads
    # (docs/METRICS.md M-1..M-5, M-9): live workspaces read /dashboard/metrics instead (Unit 11).
    require_demo_view(db, "The legacy dashboard summary")
    return uni.dashboard_summary(db, platform=platform)


DashDays = Annotated[int, Query(description="Complete days ending yesterday, in the workspace timezone", ge=1)]


def _days(days: int) -> int:
    if days not in dash_live.PERIOD_DAYS:
        raise UnprocessableError(f"days must be one of {', '.join(map(str, dash_live.PERIOD_DAYS))}", details={"field": "days"})
    return days


@dashboard.get("/metrics", response_model=ds.DashboardMetricsOut,
               summary="Live dashboard KPIs per source with status (reported / partial / unavailable / not applicable); reach is never added")
def dashboard_metrics(request: Request, db: DB, platform: Literal["all", "facebook", "instagram"] = "all", days: DashDays = 28):
    dash_live.configure(request.app.state.settings)
    return dash_live.metrics(db, platform=platform, days=_days(days))


@dashboard.get("/growth", response_model=ds.DashboardGrowthOut, summary="Daily stored values per source (gaps are null, never 0)")
def dashboard_growth(db: DB, days: DashDays = 28):
    return dash_live.growth(db, days=_days(days))


@dashboard.get("/best-posts", response_model=ds.DashboardBestPostsOut,
               summary="Top posts per platform published in the period, ranked by one reported metric")
def dashboard_best_posts(db: DB, days: DashDays = 28,
                         metric: Literal["reach", "likes", "comments", "shares", "saves", "views"] = "reach"):
    return dash_live.best_posts(db, days=_days(days), metric=metric)


@dashboard.get("/executive-brief", response_model=JsonDoc, summary="Stored AI executive brief (demo output; no model is called)")
def executive_brief(db: DB):
    return eng.executive_brief(db)


routers = [workspace, accounts, meta, campaigns, content, leads, audience, dashboard]
