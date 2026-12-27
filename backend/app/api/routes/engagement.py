"""Comments, insights, reports, notifications, activity, settings and team routes."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Path, Query, Request, Response, status

from app.api.deps import DB, commit, require, Ctx
from app.schemas import core as cs
from app.schemas import engagement as s
from app.schemas import instagram as igs
from app.schemas.ai import InsightsRequestIn
from app.schemas.base import JsonDoc
from app.schemas.inputs import TeamAccessIn, TeamInviteIn, WorkspaceSettingsIn
from app.services import engagement as svc
from app.services.instagram import queries as ig_queries
from app.services import comments_live
from app.schemas import synced as ss
from app.schemas.reports_live import LiveReportOut
from app.services import reports_live
from app.schemas.saved_live_reports import ReportRunDetailOut, SavedLiveReportIn, SavedLiveReportOut
from app.services import saved_live_reports
from app.core.errors import UnprocessableError

def IdPath():  # noqa: N802 - a fresh Path() per parameter (FastAPI binds a FieldInfo to one parameter)
    return Path(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.\-]+$")

comments = APIRouter(prefix="/comments", tags=["comments"])
insights = APIRouter(prefix="/insights", tags=["ai insights"])
reports = APIRouter(prefix="/reports", tags=["reports"])
notifications = APIRouter(prefix="/notifications", tags=["notifications"])
activity = APIRouter(prefix="/activity", tags=["activity log"])
settings = APIRouter(tags=["settings"])
team = APIRouter(prefix="/workspace/members", tags=["workspace"])


# --- comments --------------------------------------------------------------------------------
@comments.get("", response_model=s.CommentListOut, summary="Sampled comments plus the period total")
def list_comments(
    db: DB,
    status_: s.CommentStatusLiteral | None = Query(default=None, alias="status"),
    sentiment: Literal["positive", "neutral", "negative"] | None = None,
    intent: Literal["application", "eligibility", "product", "information", "feedback", "complaint", "other"] | None = None,
    content_id: str | None = Query(default=None, alias="contentId", max_length=80),
    campaign_id: str | None = Query(default=None, alias="campaignId", max_length=80),
):
    return svc.list_comments(db, status=status_, sentiment=sentiment, intent=intent, content_id=content_id, campaign_id=campaign_id)


@comments.get("/synced", response_model=ss.SyncedCommentsPageOut,
              summary="Synced Instagram and Facebook comments of this workspace, one list (read only; server-side filters and paging)")
def list_synced_comments(db: DB, platform: Literal["all", "instagram", "facebook"] = "all",
                         post_id: str | None = Query(default=None, alias="postId", min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.\-]+$"),
                         hidden: bool | None = None, thread: Literal["all", "top", "replies"] = "all",
                         q: str | None = Query(default=None, min_length=1, max_length=100, description="Case-insensitive search in text and author"),
                         page: int = Query(default=1, ge=1, le=10_000), page_size: int = Query(default=25, ge=1, le=100, alias="pageSize")):
    return comments_live.list_comments(db, platform=platform, post_id=post_id, hidden=hidden, thread=thread, q=q, page=page, page_size=page_size)


@comments.get("/summary", response_model=s.CommentSummaryOut | None,
              summary="Stored period summary of the sampled comments; null when none is stored, 409 in a live workspace")
def comment_summary(db: DB):
    return svc.comment_summary(db)


@comments.get("/live", response_model=igs.LiveCommentsOut,
              summary="Real Instagram comments of the connected accounts (newest first) with their post and AI label; read-only")
def live_comments(
    db: DB,
    q: str | None = Query(default=None, max_length=200),
    media_id: str | None = Query(default=None, alias="mediaId", max_length=80),
    sentiment: Literal["positive", "neutral", "negative"] | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return ig_queries.live_comments(db, limit=limit, offset=offset, q=q, media_id=media_id, sentiment=sentiment)


@comments.get("/sentiment-trend", response_model=list[s.SentimentTrendPointOut])
def sentiment_trend(db: DB):
    return svc.sentiment_trend(db)


@comments.post("/bulk", response_model=s.UpdatedCountOut, summary="Bulk triage status (NADIA only; nothing is posted to Instagram)")
def bulk_status(db: DB, body: s.CommentBulkIn, _perm=require("write")):
    return commit(db, svc.bulk_comment_status(db, body))


@comments.post("/{comment_id}/convert-to-lead", response_model=s.CommentConvertOut, status_code=status.HTTP_201_CREATED,
               summary="Convert a comment to a lead (idempotent: repeats return 200 with created=false; nothing is posted to Instagram)")
def convert_to_lead(db: DB, response: Response, comment_id: str = IdPath(), _perm=require("write")):
    result = svc.convert_comment_to_lead(db, comment_id)
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return commit(db, result)


@comments.get("/{comment_id}", response_model=s.InstagramCommentOut)
def get_comment(db: DB, comment_id: str = IdPath()):
    return svc.get_comment(db, comment_id)


@comments.patch("/{comment_id}", response_model=s.InstagramCommentOut, summary="Triage a comment (local state only)")
def update_comment(db: DB, body: s.CommentPatchIn, comment_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.update_comment(db, comment_id, body))


# --- insights (static paths first) -------------------------------------------------------------
@insights.get("/overview", response_model=JsonDoc, summary="Stored AI synthesis copy (demo output)")
def insights_overview(db: DB):
    return svc.insights_overview(db)


@insights.get("/actions", response_model=list[s.RecommendedActionOut])
def list_actions(db: DB):
    return svc.list_actions(db)


@insights.post("/actions/review-all", response_model=s.UpdatedCountOut)
def review_all(db: DB, _perm=require("write")):
    return commit(db, svc.review_all_actions(db))


@insights.patch("/actions/{action_id}", response_model=s.RecommendedActionOut)
def set_action_status(db: DB, body: s.ActionStatusIn, action_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.set_action_status(db, action_id, body))


@insights.post("/regenerate", status_code=status.HTTP_202_ACCEPTED, summary="Queue evidence-grounded AI insight generation for a period")
def regenerate(request: Request, db: DB, ctx: Ctx, body: InsightsRequestIn | None = None, _perm=require("write")):
    from app.api.routes.ai import enqueue_insights

    body = body or InsightsRequestIn()
    return enqueue_insights(request, db, ctx, body.start, body.end)


@insights.get("", response_model=list[s.InsightOut], summary="Insights: seeded demonstration output and AI-generated ones (``ai`` present)")
def list_insights(db: DB, category: Literal["campaign", "content", "audience", "comments", "leads"] | None = None,
                  priority: Literal["high", "medium", "low"] | None = None,
                  status_: Literal["new", "reviewed", "saved", "completed", "dismissed"] | None = Query(default=None, alias="status"),
                  origin: Literal["demo", "ai"] | None = None, include_expired: bool = Query(default=False, alias="includeExpired")):
    return svc.list_insights(db, category=category, priority=priority, status=status_, origin=origin, include_expired=include_expired)


@insights.get("/{insight_id}", response_model=s.InsightOut)
def get_insight(db: DB, insight_id: str = IdPath()):
    return svc.get_insight(db, insight_id)


@insights.patch("/{insight_id}", response_model=s.InsightOut)
def set_insight_status(db: DB, body: s.InsightStatusIn, insight_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.set_insight_status(db, insight_id, body))


@insights.post("/{insight_id}/steps/{step_id}/toggle", response_model=s.InsightOut)
def toggle_step(db: DB, insight_id: str = IdPath(), step_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.toggle_insight_step(db, insight_id, step_id))


# --- reports ---------------------------------------------------------------------------------
ReportStatus = Literal["ready", "ready_demo", "generating", "scheduled", "failed", "archived"]


@reports.get("", response_model=list[s.ReportOut], summary="Saved report configurations (figures are computed from campaign data)")
def list_reports(db: DB, status_: ReportStatus | None = Query(default=None, alias="status"), type_: s.ReportTypeLiteral | None = Query(default=None, alias="type")):
    return svc.list_reports(db, status=status_, type_=type_)


@reports.post("", response_model=s.ReportOut, status_code=status.HTTP_201_CREATED, summary="Save a report configuration (no email is sent)")
def create_report(db: DB, body: s.ReportConfigIn, _perm=require("write")):
    return commit(db, svc.create_report(db, body))


@reports.get("/reference", response_model=s.ReportReferenceOut, summary="Boost spend per campaign and CPL benchmark")
def report_reference(db: DB):
    return svc.report_reference(db)


@reports.get("/live", response_model=LiveReportOut, summary="Live performance report for a period, computed from synced data")
def live_report(db: DB, days: int = Query(28)):
    return reports_live.live_report(db, days=_live_report_days(days))


@reports.get("/live.csv", summary="The live performance report as CSV (one row per figure, with its status)")
def live_report_csv(db: DB, days: int = Query(28)):
    report = reports_live.live_report(db, days=_live_report_days(days))
    name = f"nadia-performance-{report.period.date_from.isoformat()}-{report.period.date_to.isoformat()}.csv"
    return Response(content=reports_live.report_csv(report), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@reports.get("/saved-live", response_model=list[SavedLiveReportOut], summary="Saved live reports (P2-3) with their latest runs")
def list_saved_live(db: DB):
    return saved_live_reports.list_reports(db)


@reports.post("/saved-live", response_model=SavedLiveReportOut, status_code=status.HTTP_201_CREATED,
              summary="Save a live report and generate it once from synced data (live workspaces only)")
def create_saved_live(db: DB, body: SavedLiveReportIn, _perm=require("write")):
    return commit(db, saved_live_reports.create_report(db, body))


@reports.get("/saved-live/{report_id}", response_model=SavedLiveReportOut)
def get_saved_live(db: DB, report_id: str = IdPath()):
    return saved_live_reports.get_report(db, report_id)


@reports.put("/saved-live/{report_id}", response_model=SavedLiveReportOut, summary="Change title, period, schedule or recipients")
def update_saved_live(db: DB, body: SavedLiveReportIn, report_id: str = IdPath(), _perm=require("write")):
    return commit(db, saved_live_reports.update_report(db, report_id, body))


@reports.delete("/saved-live/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_saved_live(db: DB, report_id: str = IdPath(), _perm=require("write")):
    saved_live_reports.delete_report(db, report_id)
    return commit(db, Response(status_code=status.HTTP_204_NO_CONTENT))


@reports.post("/saved-live/{report_id}/runs", response_model=ReportRunDetailOut, status_code=status.HTTP_201_CREATED,
              summary="Generate now: the last period_days complete days, computed by the server")
def generate_saved_live(db: DB, report_id: str = IdPath(), _perm=require("write")):
    return commit(db, saved_live_reports.generate_now(db, report_id))


@reports.get("/saved-live/{report_id}/runs/{run_id}", response_model=ReportRunDetailOut)
def get_saved_live_run(db: DB, report_id: str = IdPath(), run_id: str = IdPath()):
    return saved_live_reports.get_run(db, report_id, run_id)


@reports.get("/saved-live/{report_id}/runs/{run_id}/csv", summary="A run's stored figures as CSV")
def saved_live_run_csv(db: DB, report_id: str = IdPath(), run_id: str = IdPath()):
    content, name = saved_live_reports.run_csv(db, report_id, run_id)
    return Response(content=content, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"'})


XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@reports.get("/saved-live/{report_id}/runs/{run_id}/xlsx", summary="A run's stored figures as an Excel workbook (same cells as the CSV)")
def saved_live_run_xlsx(db: DB, report_id: str = IdPath(), run_id: str = IdPath()):
    content, name = saved_live_reports.run_xlsx(db, report_id, run_id)
    return Response(content=content, media_type=XLSX_TYPE, headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _live_report_days(days: int) -> int:
    from app.services.dashboard_live import PERIOD_DAYS

    if days not in PERIOD_DAYS:
        raise UnprocessableError(f"days must be one of {', '.join(map(str, PERIOD_DAYS))}", details={"field": "days"})
    return days


@reports.get("/{report_id}", response_model=s.ReportOut)
def get_report(db: DB, report_id: str = IdPath()):
    return svc.get_report(db, report_id)


@reports.put("/{report_id}", response_model=s.ReportOut)
def update_report(db: DB, body: s.ReportConfigIn, report_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.update_report(db, report_id, body))


@reports.patch("/{report_id}", response_model=s.ReportOut, summary="Archive / restore")
def archive_report(db: DB, body: s.ReportArchiveIn, report_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.set_report_archived(db, report_id, body.archived))


@reports.post("/{report_id}/regenerate", response_model=s.ReportOut)
def regenerate_report(db: DB, report_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.regenerate_report(db, report_id))


@reports.post("/{report_id}/duplicate", response_model=s.ReportOut, status_code=status.HTTP_201_CREATED)
def duplicate_report(db: DB, report_id: str = IdPath(), _perm=require("write")):
    return commit(db, svc.duplicate_report(db, report_id))


# --- notifications ---------------------------------------------------------------------------
@notifications.get("", response_model=list[s.NotificationOut],
                   summary="The signed-in member's notifications and the workspace's shared ones, newest first (pageSize ≤ 100)")
def list_notifications(db: DB, ctx: Ctx, unread: bool | None = None, category: s.NotificationCategoryLiteral | None = None,
                       page: int = Query(default=1, ge=1, le=10_000), page_size: int = Query(default=50, alias="pageSize", ge=1, le=100)):
    return svc.list_notifications(db, ctx.member_id, unread=unread, category=category, page=page, page_size=page_size)


@notifications.get("/unread-count", response_model=int)
def unread_count(db: DB, ctx: Ctx):
    return svc.unread_count(db, ctx.member_id)


@notifications.post("/mark-all-read", response_model=int, summary="Marks the member's visible notifications read; returns how many they can see")
def mark_all_read(db: DB, ctx: Ctx, _perm=require("notifications:read_state")):
    return commit(db, svc.mark_all_read(db, ctx.member_id))


@notifications.get("/preferences", response_model=JsonDoc, summary="Workspace notification settings (in-app channel and categories)")
def get_preferences(db: DB):
    return svc.notification_preferences(db)


@notifications.put("/preferences", response_model=JsonDoc, summary="Save workspace notification settings (settings:manage)")
def save_preferences(db: DB, body: s.NotificationPreferencesIn, _perm=require("settings:manage")):
    return commit(db, svc.save_notification_preferences(db, body))


@notifications.get("/preferences/me", response_model=s.MemberNotificationPreferencesOut, summary="The signed-in member's own choices")
def get_my_preferences(db: DB, ctx: Ctx, request: Request):
    return svc.member_notification_preferences(db, ctx.member_id, request.app.state.settings)


@notifications.put("/preferences/me", response_model=s.MemberNotificationPreferencesOut,
                   summary="Save the signed-in member's own choices (categories they receive; e-mail on or off)")
def save_my_preferences(db: DB, ctx: Ctx, request: Request, body: s.MemberNotificationPreferencesIn,
                        _perm=require("notifications:read_state")):
    return commit(db, svc.save_member_notification_preferences(db, ctx.member_id, body, request.app.state.settings))


@notifications.patch("/{notification_id}", response_model=s.NotificationOut)
def set_read(db: DB, ctx: Ctx, body: s.NotificationReadIn, notification_id: str = IdPath(), _perm=require("notifications:read_state")):
    return commit(db, svc.set_notification_read(db, ctx.member_id, notification_id, body.read))


@notifications.delete("/{notification_id}", response_model=dict[str, str],
                      summary="Dismiss: your own notification, or (write access) one shared by the workspace")
def dismiss(db: DB, ctx: Ctx, notification_id: str = IdPath(), _perm=require("notifications:read_state")):
    return commit(db, svc.dismiss_notification(db, ctx.member_id, notification_id, can_write=ctx.can("write")))


# --- activity --------------------------------------------------------------------------------
ActivityCategory = Literal["data_sync", "campaigns", "content", "ai", "reports", "leads", "security", "settings"]
ActivityOutcome = Literal["success", "in_progress", "warning", "failed", "resolved"]


@activity.get("", response_model=list[s.ActivityEntryOut],
              summary="Audit trail, newest first (client IP and user agent only for members who manage the team)")
def list_activity(db: DB, ctx: Ctx, category: ActivityCategory | None = None, outcome: ActivityOutcome | None = None,
                  actor_id: str | None = Query(default=None, alias="actorId", max_length=80),
                  limit: int | None = Query(default=None, ge=1, le=1000), offset: int = Query(default=0, ge=0)):
    # A member's IP address and device are personal data: only Owners and Admins (team:manage) see them.
    return svc.list_activity(db, category=category, outcome=outcome, actor_id=actor_id, limit=limit, offset=offset,
                             include_client_details=ctx.can("team:manage"))


@activity.get("/actors", response_model=list[s.ActivityActorOut])
def list_actors(db: DB):
    return svc.list_actors(db)


@activity.get("/summary", response_model=s.ActivitySummaryOut)
def activity_summary(db: DB):
    return svc.activity_summary(db)


# --- settings ----------------------------------------------------------------------------------
@settings.get("/settings", response_model=JsonDoc)
def get_settings(db: DB):
    return svc.get_settings_doc(db)


@settings.put("/settings", response_model=JsonDoc, summary="Save workspace settings (records an audit entry)")
def save_settings(db: DB, body: WorkspaceSettingsIn, _perm=require("settings:manage")):
    return commit(db, svc.save_settings(db, body))


@settings.get("/settings/environment", response_model=JsonDoc)
def settings_environment(db: DB):
    return svc.settings_environment(db)


@settings.get("/settings/notification-triggers", response_model=list[JsonDoc])
def notification_triggers(db: DB):
    return svc.notification_trigger_meta(db)


@settings.get("/me/session", response_model=JsonDoc, summary="This sign-in session: device, IP address, sign-in time and expiry")
def session_info(db: DB):
    return svc.settings_session(db)


# --- team ------------------------------------------------------------------------------------
@team.post("", response_model=s.TeamInviteOut, status_code=status.HTTP_201_CREATED,
           summary="Invite a member: a pending membership + one-time link, e-mailed when SMTP is configured")
def invite_member(db: DB, body: TeamInviteIn, request: Request, _perm=require("team:manage")):
    settings_ = request.app.state.settings
    return _mail_invite(db, settings_, commit(db, svc.invite_member(db, body, settings=settings_)))


@team.post("/{member_id}/invitation", response_model=s.TeamInviteOut,
           summary="Resend a pending invitation: a new one-time link (the previous one stops working), e-mailed when SMTP is configured")
def resend_invitation(db: DB, request: Request, member_id: str = IdPath(), _perm=require("team:manage")):
    settings_ = request.app.state.settings
    return _mail_invite(db, settings_, commit(db, svc.resend_invitation(db, member_id, settings=settings_)))


def _mail_invite(db, settings_, out):
    """After the commit (so the e-mailed link already works): send it; the response says whether SMTP accepted it."""
    from app.services.mailer import deliver_invitation

    if settings_.smtp_configured:
        workspace_name, inviter = svc.invitation_mail_context(db, out.id)
        out.email_sent = deliver_invitation(settings_, to=out.email, link=out.invite_url, workspace_name=workspace_name, inviter_name=inviter)
    return out


@team.patch("/{member_id}", response_model=cs.TeamMemberOut)
def update_member(db: DB, body: TeamAccessIn, member_id: str = IdPath(), _perm=require("team:manage")):
    return commit(db, svc.update_member_access(db, member_id, body))


@team.post("/{member_id}/approve", response_model=cs.TeamMemberOut, summary="Approve a pending self sign-up (joins as Viewer)")
def approve_member(db: DB, member_id: str = IdPath(), _perm=require("team:manage")):
    return commit(db, svc.approve_member(db, member_id))


@team.delete("/{member_id}", response_model=dict[str, str])
def remove_member(db: DB, member_id: str = IdPath(), _perm=require("team:manage")):
    return commit(db, svc.remove_member(db, member_id))


routers = [comments, insights, reports, notifications, activity, settings, team]
