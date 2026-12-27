"""Comments, AI insights (stored output), reports, notifications, activity log, settings, team."""

from __future__ import annotations

import secrets
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import distinct, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.names import name_from_email
from app.core.tenancy import WORKSPACE_KEY
from app.models import (
    ActivityActor,
    ActivityEvent,
    Campaign,
    Comment,
    CommentPeriodSummary,
    CommentSentimentDaily,
    ContentItem,
    Insight,
    InstagramAccount,
    ReferenceDocument,
    WorkspaceDocument,
    Lead,
    Notification,
    NotificationPreference,
    RecommendedAction,
    Report,
    ReportCampaign,
    ReportContentItem,
    TeamMember,
    User,
    WorkspaceSettings,
)
from app.models.enums import ActivityOutcome, CommentStatus, ReportStatus
from app.schemas import engagement as s
from app.schemas.base import ev, num
from app.schemas.core import TeamMemberOut
from app.schemas.inputs import TeamAccessIn, TeamInviteIn, WorkspaceSettingsIn

from . import notification_events
from . import notifications as notifications_core
from .common import IST, current_workspace, day_label, iso_ist, ist_wallclock, require_demo_view, session_member, utcnow, workspace_doc
from .audit import record_activity, record_user_change
from .auth import ForbiddenError
from .permissions import can_grant, can_manage_member
from .core import find_lead_by_handle, lead_out, member_out, new_lead, validate_lead_refs

# ====================================================================================== comments


def comment_out(c: Comment) -> s.InstagramCommentOut:
    return s.InstagramCommentOut(
        id=c.id, ref=c.ref, author_name=c.author_name, handle=c.handle, location=c.location, verified=c.verified, text=c.text,
        highlights=c.highlights, content_id=c.content_id, campaign_id=c.campaign_id, account_id=c.account_id,
        received_at=iso_ist(c.received_at), received_label=c.received_label, surface=c.surface, language=c.language,
        sentiment=ev(c.sentiment), intent=ev(c.intent), lead_potential=ev(c.lead_potential), intent_score=c.intent_score,
        status=ev(c.status), flagged=c.flagged, lead_id=c.lead_id, suggested_reply=c.suggested_reply, ai=c.ai,
    )


def _comment_summary_row(db: Session) -> CommentPeriodSummary:
    ws = current_workspace(db)
    row = db.scalar(select(CommentPeriodSummary).where(CommentPeriodSummary.period_start == ws.reporting_start).limit(1))
    if row is None:
        raise NotFoundError("Comment summary", ws.reporting_start.isoformat())
    return row


def comment_summary(db: Session) -> s.CommentSummaryOut | None:
    """Summary of the sampled comments for the reporting period. A live workspace gets ``DataUnavailableError`` (409;
    its comments are the live ones, see ``GET /comments/live`` and ``/comments/synced``); a demo workspace with no
    stored summary gets None."""
    require_demo_view(db, "The Instagram comments summary")
    try:
        row = _comment_summary_row(db)
    except NotFoundError:
        return None
    awaiting_now = db.scalar(
        select(func.count()).select_from(Comment).where(Comment.account_id == row.account_id, Comment.status == CommentStatus.needs_response)
    ) or 0
    # Period total minus sampled comments triaged since import (same rule as the demo service).
    needs_response = max(0, row.needs_response_total - (row.needs_response_sample_baseline - awaiting_now))
    return s.CommentSummaryOut(
        account_id=row.account_id, period={"start": row.period_start.isoformat(), "end": row.period_end.isoformat()},
        total_comments=row.total_comments, total_delta_pct=num(row.total_delta_pct), baseline_comments=row.baseline_comments,
        sentiment=s.SentimentTotalsOut(positive=row.sentiment_positive, neutral=row.sentiment_neutral, negative=row.sentiment_negative),
        potential_leads=row.potential_leads, potential_leads_delta_label=row.potential_leads_delta_label, needs_response=needs_response,
        responded=row.responded, resolved=row.resolved, avg_sentiment_score=num(row.avg_sentiment_score),
        avg_sentiment_delta_pts=num(row.avg_sentiment_delta_pts), classification_confidence=num(row.classification_confidence),
        intents=row.intents, response_queue=row.response_queue, strategic_intel=row.strategic_intel,
        strategic_intel_confidence=num(row.strategic_intel_confidence), peak_note=row.peak_note,
    )


def sentiment_trend(db: Session) -> list[s.SentimentTrendPointOut]:
    ws = current_workspace(db)
    rows = db.scalars(select(CommentSentimentDaily).where(CommentSentimentDaily.day.between(ws.reporting_start, ws.reporting_end)).order_by(CommentSentimentDaily.day))
    return [s.SentimentTrendPointOut(date=day_label(r.day), positive=r.positive, neutral=r.neutral, negative=r.negative, score=num(r.score)) for r in rows]


def list_comments(db: Session, *, status: str | None = None, sentiment: str | None = None, intent: str | None = None,
                  content_id: str | None = None, campaign_id: str | None = None) -> s.CommentListOut:
    query = select(Comment).order_by(Comment.position, Comment.received_at.desc())
    for column, value in ((Comment.status, status), (Comment.sentiment, sentiment), (Comment.intent, intent),
                          (Comment.content_id, content_id), (Comment.campaign_id, campaign_id)):
        if value:
            query = query.where(column == value)
    items = [comment_out(c) for c in db.scalars(query)]
    sample_size = db.scalar(select(func.count()).select_from(Comment)) or 0
    try:
        total = _comment_summary_row(db).total_comments
    except NotFoundError:
        total = sample_size
    return s.CommentListOut(items=items, sample_size=sample_size, total_comments=total)


def _get_comment(db: Session, comment_id: str) -> Comment:
    comment = db.get(Comment, comment_id)
    if comment is None:
        raise NotFoundError("Comment", comment_id)
    return comment


def get_comment(db: Session, comment_id: str) -> s.InstagramCommentOut:
    return comment_out(_get_comment(db, comment_id))


def update_comment(db: Session, comment_id: str, body: s.CommentPatchIn) -> s.InstagramCommentOut:
    """Local triage state only — no reply or moderation action reaches Instagram."""
    comment = _get_comment(db, comment_id)
    patch = body.model_dump(exclude_unset=True)
    for key in ("status", "flagged"):
        if key in patch and patch[key] is None:
            raise UnprocessableError(f"{key} cannot be null", details={"field": key})
    if patch.get("lead_id") and db.get(Lead, patch["lead_id"]) is None:
        raise NotFoundError("Lead", patch["lead_id"])
    lead_after = patch["lead_id"] if "lead_id" in patch else comment.lead_id
    if patch.get("status") == "lead_created" and not lead_after:
        raise UnprocessableError("Use POST /comments/{id}/convert-to-lead (or provide leadId) to mark a comment as lead_created.",
                                 details={"field": "status"})
    for key in ("status", "flagged", "lead_id"):  # explicit allow-list
        if key in patch:
            setattr(comment, key, patch[key])
    db.flush()
    return comment_out(comment)


def bulk_comment_status(db: Session, body: s.CommentBulkIn) -> s.UpdatedCountOut:
    if body.status == "lead_created":
        raise UnprocessableError("Comments are marked lead_created by converting them, not by bulk status.", details={"field": "status"})
    ids = list(dict.fromkeys(body.ids))
    result = db.execute(update(Comment).where(Comment.id.in_(ids)).values(status=body.status))
    updated = result.rowcount or 0
    if updated:
        record_user_change(
            db, category="leads", kind="Comment Triage", icon="forum", title="Comments Triaged",
            summary=f"Set {updated} comment{'' if updated == 1 else 's'} to {body.status.replace('_', ' ')}.",
            target_label=f"{updated} comments", target_to="/comments", module="Comments Intelligence",
            payload={"type": "COMMENTS_BULK_STATUS", "status": body.status, "comment_ids": ids[:50]},
            narrative_suffix="Triage state is stored in NADIA only — nothing was posted to Instagram.",
        )
    return s.UpdatedCountOut(updated=updated)


def convert_comment_to_lead(db: Session, comment_id: str, *, audit: bool = True) -> s.CommentConvertOut:
    """Idempotent: converting the same comment twice (or a commenter who is already a lead) never
    creates a second lead. Lead creation and the comment update happen in one transaction.
    ``audit=False``: the caller records its own audit entry (the agents runner, which has no signed-in user)."""
    comment = _get_comment(db, comment_id)

    if comment.lead_id:  # already converted / linked → repeated request
        lead = db.get(Lead, comment.lead_id)
        if lead is not None:
            if ev(comment.status) != "lead_created":
                comment.status = "lead_created"
                db.flush()
            return s.CommentConvertOut(lead=lead_out(lead), comment=comment_out(comment), created=False)

    if not comment.campaign_id:
        raise ConflictError("This comment is not attributed to a campaign, so it cannot become a campaign lead.",
                            details={"commentId": comment.id})

    lead = db.scalar(select(Lead).where(Lead.source_comment_id == comment.id)) or find_lead_by_handle(db, comment.handle)
    created = False
    if lead is None:
        fields = dict(
            campaign_id=comment.campaign_id, content_id=comment.content_id, name=comment.author_name, handle=comment.handle,
            location=comment.location or "Unknown", score=comment.intent_score, source="comment", first_message=comment.text,
            notes=f"Converted from Instagram comment {comment.ref} in Comments Intelligence.",
        )
        validate_lead_refs(db, comment.campaign_id, comment.content_id)
        try:
            with db.begin_nested():  # savepoint: a concurrent duplicate only rolls back this insert
                lead = new_lead(db, source_comment_id=comment.id, **fields)
            created = True
        except IntegrityError:
            lead = db.scalar(select(Lead).where(Lead.source_comment_id == comment.id)) or find_lead_by_handle(db, comment.handle)
            if lead is None:
                raise

    comment.lead_id = lead.id
    comment.status = "lead_created"
    db.flush()
    if not audit:
        return s.CommentConvertOut(lead=lead_out(lead), comment=comment_out(comment), created=created)
    record_user_change(
        db, category="leads", kind="Comment → Lead", icon="person_add", title="Comment Converted to Lead" if created else "Comment Linked to Lead",
        summary=(f"Created lead {lead.name} (@{lead.handle}) from comment {comment.ref}." if created
                 else f"Linked comment {comment.ref} to existing lead {lead.name} (@{lead.handle})."),
        target_label=f"@{lead.handle}", target_to=f"/leads?lead={lead.id}", module="Leads", account_id=comment.account_id,
        payload={"type": "COMMENT_CONVERTED", "comment_id": comment.id, "lead_id": lead.id, "created": created},
        narrative_suffix="No reply was posted to Instagram.",
    )
    return s.CommentConvertOut(lead=lead_out(lead), comment=comment_out(comment), created=created)


# ====================================================================================== insights


def insight_out(i: Insight) -> s.InsightOut:
    return s.InsightOut(
        id=i.id, category=ev(i.category), priority=ev(i.priority), confidence=i.confidence, title=i.title, observed=i.observed,
        interpretation=i.interpretation, impact=i.impact, primary_link=i.primary_link, generated_at=i.generated_label,
        status=ev(i.status), completed_step_ids=i.completed_step_ids, detail=i.detail, ai=i.ai_meta if i.origin == "ai" else None,
    )


def action_out(a: RecommendedAction) -> s.RecommendedActionOut:
    return s.RecommendedActionOut(
        id=a.id, priority=ev(a.priority), title=a.title, rationale=a.rationale, metric=a.metric, metric_note=a.metric_note,
        metric_note_tone=a.metric_note_tone, impact=a.impact, target=a.target, insight_id=a.insight_id, status=ev(a.status), feedback=a.feedback,
    )


def list_insights(db: Session, *, category: str | None = None, priority: str | None = None, status: str | None = None,
                  origin: str | None = None, include_expired: bool = False) -> list[s.InsightOut]:
    query = select(Insight).order_by(Insight.position, Insight.generated_at.desc().nulls_last(), Insight.id)
    if origin:
        query = query.where(Insight.origin == origin)
    if not include_expired:  # expired AI insights stay available by id (and when saved/completed) but leave the feed
        query = query.where((Insight.expires_at.is_(None)) | (Insight.expires_at > utcnow()) | (Insight.status.in_(("saved", "completed"))))
    for column, value in ((Insight.category, category), (Insight.priority, priority), (Insight.status, status)):
        if value:
            query = query.where(column == value)
    return [insight_out(i) for i in db.scalars(query)]


def _get_insight(db: Session, insight_id: str) -> Insight:
    insight = db.get(Insight, insight_id)
    if insight is None:
        raise NotFoundError("Insight", insight_id)
    return insight


def get_insight(db: Session, insight_id: str) -> s.InsightOut:
    return insight_out(_get_insight(db, insight_id))


def set_insight_status(db: Session, insight_id: str, body: s.InsightStatusIn) -> s.InsightOut:
    insight = _get_insight(db, insight_id)
    before = ev(insight.status)
    insight.status = body.status
    db.flush()
    if before != body.status:
        record_user_change(
            db, category="ai", kind="Insight Review", icon="auto_awesome", title=f"Insight {body.status.capitalize()}",
            summary=f"Marked insight \"{insight.title}\" as {body.status}.", target_label=insight.id,
            target_to=f"/ai-insights/{insight.id}", module="AI insight", diff=[{"field": "Status", "before": before, "after": body.status}],
            payload={"type": "INSIGHT_STATUS", "insight_id": insight.id, "status": body.status},
            narrative_suffix="Insights are stored demo output; no AI model or campaign was changed.",
        )
    return insight_out(insight)


def toggle_insight_step(db: Session, insight_id: str, step_id: str) -> s.InsightOut:
    insight = _get_insight(db, insight_id)
    steps = {step.get("id") for step in (insight.detail or {}).get("steps", [])}
    if step_id not in steps:
        raise NotFoundError("Action step", step_id)
    done = list(insight.completed_step_ids)
    insight.completed_step_ids = [x for x in done if x != step_id] if step_id in done else [*done, step_id]
    db.flush()
    return insight_out(insight)


def list_actions(db: Session) -> list[s.RecommendedActionOut]:
    return [action_out(a) for a in db.scalars(select(RecommendedAction).order_by(RecommendedAction.position, RecommendedAction.id))]


def set_action_status(db: Session, action_id: str, body: s.ActionStatusIn) -> s.RecommendedActionOut:
    action = db.get(RecommendedAction, action_id)
    if action is None:
        raise NotFoundError("Recommended action", action_id)
    before = ev(action.status)
    action.status = body.status
    action.feedback = body.feedback
    db.flush()
    if before != body.status:
        record_user_change(
            db, category="ai", kind="Recommendation", icon="task_alt", title=f"Recommendation {body.status.replace('_', ' ').capitalize()}",
            summary=f"Set recommended action \"{action.title}\" to {body.status.replace('_', ' ')}.", target_label=action.id,
            target_to=f"/ai-insights/{action.insight_id}", module="AI insight",
            diff=[{"field": "Status", "before": before, "after": body.status}],
            payload={"type": "ACTION_STATUS", "action_id": action.id, "status": body.status, "has_feedback": bool(body.feedback)},
            narrative_suffix="Tracked in NADIA only — NADIA does not change Instagram campaigns automatically.",
        )
    return action_out(action)


def review_all_actions(db: Session) -> s.UpdatedCountOut:
    result = db.execute(update(RecommendedAction).where(RecommendedAction.status == "pending_review").values(status="reviewed"))
    return s.UpdatedCountOut(updated=result.rowcount or 0)


def insights_overview(db: Session) -> dict:
    require_demo_view(db, "The AI insights overview")
    return workspace_doc(db, "insights_overview")


def executive_brief(db: Session) -> dict:
    require_demo_view(db, "The executive brief")
    return workspace_doc(db, "executive_brief")


# ======================================================================================= reports

# Report numbers continue the seeded series (#REP-2024-884 …) so codes stay unique and sortable.
REPORT_SERIES = "2024"

REPORT_ICONS = {
    "campaign_performance": "description", "content_reel": "movie", "audience": "pie_chart", "comments_sentiment": "forum",
    "lead_generation": "contact_page", "executive_summary": "summarize",
}


def _report_event(db: Session, report: Report, title: str, summary: str, action: str) -> None:
    record_user_change(
        db, category="reports", kind="Report", icon="assessment", title=title, summary=f"{report.code} \"{report.title}\": {summary}",
        target_label=report.code, target_to=f"/reports/{report.id}", module="Reports", account_id=report.account_id,
        payload={"type": f"REPORT_{action}", "report_id": report.id},
        narrative_suffix="Only the report configuration is stored; figures are computed from campaign data and nothing was emailed.",
    )


def report_out(r: Report) -> s.ReportOut:
    return s.ReportOut(
        id=r.id, code=r.code, title=r.title, type=ev(r.type), scope=ev(r.scope), account_id=r.account_id,
        campaign_ids=[link.campaign_id for link in r.campaign_links],
        content_ids=[link.content_id for link in r.content_links] if r.has_content_focus else None,
        period={"start": r.period_start.isoformat(), "end": r.period_end.isoformat()}, metrics=r.metrics, sections=r.sections,
        compare_baseline=r.compare_baseline, formats=r.formats, schedule=ev(r.schedule), recipients=r.recipients, status=ev(r.status),
        icon=r.icon, generated_at=ist_wallclock(r.generated_at), generated_label=r.generated_label, created_by=r.created_by,
        next_run_label=r.next_run_label, failure_reason=r.failure_reason, narrative=r.narrative,
    )


def list_reports(db: Session, *, status: str | None = None, type_: str | None = None) -> list[s.ReportOut]:
    # P2-3: live saved reports have their own endpoints (``/reports/saved-live``); this list is the sample engine's.
    query = select(Report).where(Report.source == "sample").order_by(Report.generated_at.desc(), Report.id)
    if status:
        query = query.where(Report.status == status)
    if type_:
        query = query.where(Report.type == type_)
    return [report_out(r) for r in db.scalars(query)]


def _get_report(db: Session, report_id: str) -> Report:
    report = db.get(Report, report_id)
    if report is None or str(getattr(report.source, "value", report.source)) != "sample":
        raise NotFoundError("Report", report_id)
    return report


def get_report(db: Session, report_id: str) -> s.ReportOut:
    return report_out(_get_report(db, report_id))


def report_reference(db: Session) -> s.ReportReferenceOut:
    require_demo_view(db, "Report figures")
    spend = {cid: amount for cid, amount in db.execute(select(Campaign.id, Campaign.boost_spend_inr).where(Campaign.boost_spend_inr.is_not(None)))}
    return s.ReportReferenceOut(boost_spend_inr=spend, cpl_benchmark_inr=workspace_doc(db, "report_reference")["cplBenchmarkInr"])


def _apply_report_config(db: Session, report: Report, body: s.ReportConfigIn) -> None:
    if db.get(InstagramAccount, body.account_id) is None:
        raise NotFoundError("Instagram account", body.account_id)
    known = set(db.scalars(select(Campaign.id).where(Campaign.id.in_(body.campaign_ids))))
    if missing := [cid for cid in body.campaign_ids if cid not in known]:
        raise NotFoundError("Campaign", missing[0])
    if body.content_ids:
        known_content = set(db.scalars(select(ContentItem.id).where(ContentItem.id.in_(body.content_ids))))
        if missing := [cid for cid in body.content_ids if cid not in known_content]:
            raise NotFoundError("Content", missing[0])
    report.title, report.type, report.scope, report.account_id = body.title.strip(), body.type, body.scope, body.account_id
    report.period_start, report.period_end = date.fromisoformat(body.period.start), date.fromisoformat(body.period.end)
    report.metrics, report.sections, report.formats = list(body.metrics), list(body.sections), list(body.formats)
    report.compare_baseline, report.schedule, report.recipients = body.compare_baseline, body.schedule, list(body.recipients)
    report.has_content_focus = body.content_ids is not None
    report.campaign_links = [ReportCampaign(campaign_id=cid, position=i) for i, cid in enumerate(dict.fromkeys(body.campaign_ids))]
    report.content_links = [ReportContentItem(content_id=cid, position=i) for i, cid in enumerate(dict.fromkeys(body.content_ids or []))]
    report.next_run_label = "Saved schedule — delivery requires a scheduler (not configured)" if body.schedule != "none" else None


def _next_report_number(db: Session) -> int:
    codes = db.scalars(select(Report.code)).all()
    return max((int("".join(ch for ch in code if ch.isdigit())[-3:]) for code in codes), default=0) + 1


def create_report(db: Session, body: s.ReportConfigIn) -> s.ReportOut:
    n = _next_report_number(db)
    report = Report(
        id=f"rep-{REPORT_SERIES}-{n}", code=f"#REP-{REPORT_SERIES}-{n}", status=ReportStatus.ready_demo, icon=REPORT_ICONS[body.type],
        generated_at=utcnow(), generated_label="Just now", created_by=session_member(db).name,
    )
    _apply_report_config(db, report, body)
    db.add(report)
    db.flush()
    _report_event(db, report, "Report Configured", "saved a new report configuration.", "CREATED")
    return report_out(report)


def update_report(db: Session, report_id: str, body: s.ReportConfigIn) -> s.ReportOut:
    report = _get_report(db, report_id)
    keep_scheduled = report.status == ReportStatus.scheduled and body.schedule != "none"
    archived = report.status == ReportStatus.archived
    _apply_report_config(db, report, body)
    if not archived:
        report.icon = REPORT_ICONS[body.type]
    if not (keep_scheduled or archived):
        report.status = ReportStatus.ready_demo
    if not keep_scheduled:
        report.generated_at = utcnow()
        report.generated_label = "Updated just now"
    report.failure_reason = None
    db.flush()
    _report_event(db, report, "Report Configuration Updated", "updated the report configuration.", "UPDATED")
    return report_out(report)


def regenerate_report(db: Session, report_id: str) -> s.ReportOut:
    """Recomputes from stored data only (figures are derived on read) — no external call is made."""
    report = _get_report(db, report_id)
    report.status, report.failure_reason, report.icon = ReportStatus.ready_demo, None, REPORT_ICONS[ev(report.type)]
    report.generated_at, report.generated_label = utcnow(), "Regenerated just now"
    db.flush()
    _report_event(db, report, "Report Regenerated", "recomputed from stored campaign data.", "REGENERATED")
    return report_out(report)


def duplicate_report(db: Session, report_id: str) -> s.ReportOut:
    source = _get_report(db, report_id)
    n = _next_report_number(db)
    copy = Report(
        id=f"rep-{REPORT_SERIES}-{n}", code=f"#REP-{REPORT_SERIES}-{n}", title=f"{source.title} (Copy)", type=source.type, scope=source.scope,
        account_id=source.account_id, period_start=source.period_start, period_end=source.period_end, metrics=list(source.metrics),
        sections=list(source.sections), compare_baseline=source.compare_baseline, formats=list(source.formats), schedule=source.schedule,
        recipients=list(source.recipients), has_content_focus=source.has_content_focus, status=ReportStatus.ready_demo,
        icon=REPORT_ICONS[ev(source.type)], generated_at=utcnow(), generated_label="Just now", created_by=session_member(db).name,
        next_run_label=source.next_run_label, narrative=source.narrative,
        campaign_links=[ReportCampaign(campaign_id=l.campaign_id, position=l.position) for l in source.campaign_links],
        content_links=[ReportContentItem(content_id=l.content_id, position=l.position) for l in source.content_links],
    )
    db.add(copy)
    db.flush()
    _report_event(db, copy, "Report Duplicated", f"copied from {source.code}.", "DUPLICATED")
    return report_out(copy)


def set_report_archived(db: Session, report_id: str, archived: bool) -> s.ReportOut:
    report = _get_report(db, report_id)
    report.status = ReportStatus.archived if archived else ReportStatus.ready
    report.icon = "archive" if archived else REPORT_ICONS[ev(report.type)]
    db.flush()
    _report_event(db, report, "Report Archived" if archived else "Report Restored", "archived." if archived else "restored.", "ARCHIVED" if archived else "RESTORED")
    return report_out(report)


# ================================================================================= notifications


def notification_out(n: Notification, now: datetime | None = None) -> s.NotificationOut:
    time_label, timestamp_label, group = n.time_label, n.timestamp_label, ev(n.group)
    real = not n.is_demo  # seed rows keep their designed labels; real rows get labels from their creation time
    if real and n.created_at is not None:
        time_label, timestamp_label, group = notifications_core.relative_labels(n.created_at, now)
    return s.NotificationOut(
        id=n.id, category=ev(n.category), priority=ev(n.priority), title=n.title, body=n.body, emphasis=n.emphasis, quote=n.quote,
        time_label=time_label, timestamp_label=timestamp_label, group=group, read=n.read, href=n.href, icon=n.icon,
        tone=ev(n.tone), badge=n.badge, tags=n.tags, primary_action=n.primary_action, secondary_action=n.secondary_action,
        meta=n.meta, report_id=n.report_id,
        created_at=iso_ist(n.created_at) if real and n.created_at is not None else None,
        scope=("personal" if n.recipient_member_id else "workspace") if real else None,
        event_type=n.event_type, entity_type=n.entity_type, entity_id=n.entity_id,
    )


def list_notifications(db: Session, member_id: str, *, unread: bool | None = None, category: str | None = None, page: int = 1,
                       page_size: int = 50) -> list[s.NotificationOut]:
    """The member's own notifications plus the workspace's shared ones (never another member's), newest first."""
    query = notifications_core.inbox_query(member_id, unread=unread, category=category).offset((page - 1) * page_size).limit(page_size)
    now = utcnow()
    return [notification_out(n, now) for n in db.scalars(query)]


def unread_count(db: Session, member_id: str) -> int:
    return notifications_core.unread_count(db, member_id)


def set_notification_read(db: Session, member_id: str, notification_id: str, read: bool) -> s.NotificationOut:
    n = notifications_core.get_visible(db, member_id, notification_id)
    if n is None:  # another member's notification does not exist for this member
        raise NotFoundError("Notification", notification_id)
    n.read = read
    n.read_at = utcnow() if read else None
    db.flush()
    return notification_out(n)


def mark_all_read(db: Session, member_id: str) -> int:
    return notifications_core.mark_all_read(db, member_id)


def dismiss_notification(db: Session, member_id: str, notification_id: str, *, can_write: bool) -> dict[str, str]:
    n = notifications_core.get_visible(db, member_id, notification_id)
    if n is None:
        raise NotFoundError("Notification", notification_id)
    if n.recipient_member_id is None and not can_write:  # a shared row disappears for everyone: editors and up only
        raise ForbiddenError("Your role cannot dismiss a notification shared by the whole workspace.")
    db.delete(n)
    db.flush()
    return {"id": notification_id}


def member_notification_preferences(db: Session, member_id: str, settings: Settings) -> s.MemberNotificationPreferencesOut:
    pref = db.get(NotificationPreference, member_id)
    ws = notifications_core.workspace_preferences(db)
    available, reason = notifications_core.email_status(settings)
    chosen = (pref.categories if pref else None) or {}
    ws_categories = ws.get("categories") or {}
    return s.MemberNotificationPreferencesOut(
        categories={c: c in notifications_core.MANDATORY or chosen.get(c) is not False for c in notifications_core.CATEGORIES},
        mandatory=sorted(notifications_core.MANDATORY),
        workspace_off=[c for c in notifications_core.CATEGORIES if c not in notifications_core.MANDATORY
                       and ((ws.get("channels") or {}).get("inApp") is False or ws_categories.get(c) is False)],
        email=s.MemberEmailPreferenceOut(enabled=bool(pref and pref.email_enabled), available=available, unavailable_reason=reason),
    )


def save_member_notification_preferences(db: Session, member_id: str, body: s.MemberNotificationPreferencesIn,
                                         settings: Settings) -> s.MemberNotificationPreferencesOut:
    off = [c for c, on in body.categories.items() if on is False and c in notifications_core.MANDATORY]
    if off:
        raise UnprocessableError("Security notifications cannot be switched off.", details={"field": "categories", "categories": off})
    pref = db.get(NotificationPreference, member_id)
    if pref is None:
        pref = NotificationPreference(member_id=member_id, categories={}, email_enabled=False)
        db.add(pref)
    pref.categories = {**(pref.categories or {}), **{c: bool(on) for c, on in body.categories.items()}}
    if body.email_enabled is not None:
        pref.email_enabled = body.email_enabled
    db.flush()
    return member_notification_preferences(db, member_id, settings)


def _settings_row(db: Session) -> WorkspaceSettings:
    row = db.get(WorkspaceSettings, current_workspace(db).id)
    if row is None:
        raise NotFoundError("Workspace settings", "current")
    return row


def notification_preferences(db: Session) -> dict:
    return _settings_row(db).notification_preferences


def save_notification_preferences(db: Session, body: s.NotificationPreferencesIn) -> dict:
    row = _settings_row(db)
    before = row.notification_preferences
    row.notification_preferences = body.model_dump(by_alias=True)
    db.flush()
    if before != row.notification_preferences:
        record_user_change(
            db, category="settings", kind="Config Change", icon="notifications", title="Notification Preferences Updated",
            summary="Updated notification channels, thresholds or categories.", target_label="Notifications",
            target_to="/notifications", module="Notifications", payload={"type": "NOTIFICATION_PREFERENCES_UPDATED"},
            narrative_suffix="Saved in NADIA only — no email, SMS or WhatsApp delivery exists in this phase.",
        )
    return row.notification_preferences


# ====================================================================================== activity


def _short_name(name: str) -> str:
    first, _, last = name.partition(" ")
    return f"{first} {last[0]}." if last else first


def list_actors(db: Session) -> list[s.ActivityActorOut]:
    members = db.scalars(select(TeamMember).order_by(TeamMember.position, TeamMember.created_at))
    systems = db.scalars(select(ActivityActor).order_by(ActivityActor.position))
    return [
        *(s.ActivityActorOut(id=m.id, kind="member", name=m.name, short_label=f"Operator: {_short_name(m.name)}", email=m.email,
                             role=f"{m.role} · {ev(m.access)}") for m in members),
        *(s.ActivityActorOut(id=a.id, kind=ev(a.kind), name=a.name, short_label=a.short_label, icon=a.icon) for a in systems),
    ]


def activity_out(e: ActivityEvent, *, include_client_details: bool = False) -> s.ActivityEntryOut:
    """``include_client_details``: the client IP address and user agent (personal data of the member who acted). Off
    unless the caller manages the team; the request id, which identifies nobody, is always included."""
    return s.ActivityEntryOut(
        id=e.id, timestamp=ist_wallclock(e.occurred_at), category=ev(e.category), kind=e.kind, kind_icon=e.kind_icon, kind_tone=e.kind_tone,
        kind_icon_class=e.kind_icon_class, title=e.title, title_tag=e.title_tag, summary=e.summary, narrative=e.narrative, target=e.target,
        actor_id=e.actor_id, account_id=e.account_id, outcome=ev(e.outcome), outcome_label=e.outcome_label,
        response_status=e.response_status, origin=e.origin,
        ip_address=e.ip_address if include_client_details else None, user_agent=e.user_agent if include_client_details else None,
        request_id=e.request_id, payload=e.payload, diff=e.diff,
    )


def list_activity(db: Session, *, category: str | None = None, outcome: str | None = None, actor_id: str | None = None,
                  limit: int | None = None, offset: int = 0, include_client_details: bool = False) -> list[s.ActivityEntryOut]:
    query = select(ActivityEvent).order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.created_at.desc(), ActivityEvent.id.desc())
    for column, value in ((ActivityEvent.category, category), (ActivityEvent.outcome, outcome), (ActivityEvent.actor_id, actor_id)):
        if value:
            query = query.where(column == value)
    query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    return [activity_out(e, include_client_details=include_client_details) for e in db.scalars(query)]


def _previous_period_events(db: Session, start: datetime, end: datetime) -> int:
    """The demo workspace keeps its documented comparison figure; any other workspace counts its real audit rows in the
    period of equal length just before the reporting period (no stored constant)."""
    doc = db.scalar(select(WorkspaceDocument.document).where(WorkspaceDocument.key == "activity_meta"))
    if isinstance(doc, dict) and isinstance(doc.get("previousPeriodEventTotal"), int):
        return doc["previousPeriodEventTotal"]
    previous_start = start - (end - start)
    return int(db.scalar(select(func.count()).select_from(ActivityEvent)
                         .where(ActivityEvent.occurred_at >= previous_start, ActivityEvent.occurred_at < start)) or 0)


def activity_summary(db: Session) -> s.ActivitySummaryOut:
    ws = current_workspace(db)
    start = datetime.combine(ws.reporting_start, time.min, IST)
    end = datetime.combine(ws.reporting_end + timedelta(days=1), time.min, IST)
    member_ids = select(TeamMember.id).where(TeamMember.workspace_id == ws.id)
    in_period = (ActivityEvent.occurred_at >= start) & (ActivityEvent.occurred_at < end)
    is_operator = ActivityEvent.actor_id.in_(member_ids)
    issue = ActivityEvent.outcome.in_([ActivityOutcome.warning, ActivityOutcome.failed, ActivityOutcome.resolved])
    row = db.execute(
        select(
            func.count(),
            func.count().filter(~is_operator),
            func.count().filter(~is_operator & (ActivityEvent.outcome != ActivityOutcome.failed)),
            func.count().filter(issue),
            func.count().filter(ActivityEvent.outcome == ActivityOutcome.resolved),
            func.count(distinct(ActivityEvent.actor_id)).filter(is_operator),
        ).where(in_period)
    ).one()
    total, automated, automated_ok, issues, addressed, active_ops = (int(x or 0) for x in row)
    return s.ActivitySummaryOut(
        total=total, previous_period_total=_previous_period_events(db, start, end), automated=automated,
        operator=total - automated, issues=issues, issues_addressed=addressed, active_operators=active_ops,
        pipeline_health=num(automated_ok / automated * 100) if automated else None,
    )


# ====================================================================================== settings

SETTING_LABELS = {
    "general.displayName": "Workspace display name", "general.timezone": "Time zone", "general.dateFormat": "Date format",
    "general.numberFormat": "Number format", "general.defaultAccountId": "Default Instagram account",
    "general.denseGrid": "Dense enterprise data grid", "general.deltaBadges": "Period-over-period delta badges",
    "sync.enabled": "Automated ingestion", "sync.intervalHours": "Sync interval (hours)", "sync.streams.media": "Stream: Media telemetry",
    "sync.streams.audience": "Stream: Audience demographics", "sync.streams.comments": "Stream: Comments & NLP",
    "sync.streams.stories": "Stream: 24h Story telemetry", "sync.retentionDays": "Telemetry retention (days)",
    "sync.autoRetry": "Automatic retry on 429", "ai.enabled": "AI synthesis engine", "ai.categories.campaignDiagnostics": "AI: Campaign diagnostics",
    "ai.categories.fatigueAlerts": "AI: Reel fatigue alerts", "ai.categories.sentiment": "AI: Sentiment & intent",
    "ai.categories.leadAttribution": "AI: Lead attribution", "ai.confidenceThreshold": "Minimum confidence (%)",
    "ai.minSampleSize": "Minimum sample size", "notifications.digestEnabled": "Morning digest", "notifications.digestTime": "Morning digest time",
}
SECTION_TAB = {"general": "general", "sync": "data-sync", "ai": "ai", "notifications": "notifications"}


def _flatten(obj: Any, prefix: str = "", out: dict[str, str] | None = None) -> dict[str, str]:
    out = {} if out is None else out
    if isinstance(obj, dict):
        for key, value in obj.items():
            _flatten(value, f"{prefix}.{key}" if prefix else key, out)
    else:
        if isinstance(obj, list):
            text = " + ".join(map(str, obj)) or "None"
        elif isinstance(obj, bool):
            text = "On" if obj else "Off"
        else:
            text = str(num(obj) if isinstance(obj, float) else obj)
        out[prefix] = text
    return out


def settings_out(row: WorkspaceSettings) -> dict[str, Any]:
    return {"general": row.general, "sync": row.sync, "ai": row.ai, "notifications": row.notifications,
            "updatedAt": row.updated_at_label, "updatedBy": row.updated_by}


def get_settings_doc(db: Session) -> dict[str, Any]:
    out = settings_out(_settings_row(db))
    general = out["general"] if isinstance(out["general"], dict) else {}
    account_id = general.get("defaultAccountId")
    if account_id and db.get(InstagramAccount, account_id) is None:  # e.g. a sample account seen from a live workspace
        out["general"] = {**general, "defaultAccountId": ""}
    return out


def save_settings(db: Session, body: WorkspaceSettingsIn) -> dict[str, Any]:
    row = _settings_row(db)
    # Empty until an Instagram account is connected (a brand-new workspace has none).
    if body.general.default_account_id and db.get(InstagramAccount, body.general.default_account_id) is None:
        raise NotFoundError("Instagram account", body.general.default_account_id)
    after = body.model_dump(by_alias=True)
    before = {"general": row.general, "sync": row.sync, "ai": row.ai, "notifications": row.notifications}
    a, b = _flatten(before), _flatten(after)
    triggers = {t["id"]: t["label"] for t in notification_trigger_meta(db)}
    labels = {**SETTING_LABELS}
    for tid, label in triggers.items():
        labels |= {f"notifications.triggers.{tid}.enabled": label, f"notifications.triggers.{tid}.channels": f"{label} channels",
                   f"notifications.triggers.{tid}.threshold": f"{label} threshold"}
    diff = [{"key": k, "field": labels.get(k, k), "before": a.get(k, "—"), "after": b[k]} for k in b if a.get(k) != b[k]]

    member = session_member(db)
    row.general, row.sync, row.ai, row.notifications = after["general"], after["sync"], after["ai"], after["notifications"]
    row.updated_at_label = "Just now"
    row.updated_by = member.name
    if diff:
        fields = ", ".join(d["field"] for d in diff[:3]) + ("…" if len(diff) > 3 else "")
        record_activity(
            db, category="settings", kind="Config Change", kind_icon="settings", kind_tone="neutral", kind_icon_class="text-text-secondary",
            title="Workspace Settings Updated", summary=f"Updated {len(diff)} setting{'' if len(diff) == 1 else 's'}: {fields}.",
            narrative=f"{member.name} saved workspace configuration changes through the NADIA API. Stored in the NADIA database only — no scheduler, AI engine or notification provider is connected in this phase.",
            target={"label": "Sys/Settings", "to": f"/settings?tab={SECTION_TAB.get(diff[0]['key'].split('.')[0], 'general')}", "module": "Settings"},
            actor_id=member.id, payload={"type": "SETTINGS_UPDATED", "changed_fields": [d["key"] for d in diff]},
            diff=[{"field": d["field"], "before": d["before"], "after": d["after"]} for d in diff],
        )
    db.flush()
    return settings_out(row)


def _reference_or(db: Session, key: str, default: Any) -> Any:
    """Reference content when the database has it (seeded development data), else a built-in default — a production
    database is migrated but never seeded."""
    doc = db.get(ReferenceDocument, key)
    return doc.document if doc is not None else default


# Built-in definitions of the three notification triggers (product UI text, not demo data).
DEFAULT_TRIGGER_META = [
    {"id": "tokenExpiry", "label": "Instagram Token Expiry Alert",
     "description": "Dispatched when Meta Page Access Tokens approach expiry within < {n} calendar days.", "icon": "crisis_alert",
     "iconClass": "text-amber-600", "thresholdLabel": "Warn when expiry is within", "thresholdUnit": "days", "min": 1, "max": 30},
    {"id": "highIntentLead", "label": "High-Intent Financial Lead Ingestion",
     "description": "Instant ping when user comment scores {n}+ on agent partnership intent model.", "icon": "contact_mail",
     "iconClass": "text-sky-600", "thresholdLabel": "Minimum AI intent score", "thresholdUnit": "score (0–100)", "min": 50, "max": 100},
    {"id": "sentimentAnomaly", "label": "Sentiment Anomaly Detection",
     "description": "Triggered when negative comments exceed {n}% spike baseline within 2 consecutive hours.", "icon": "trending_down",
     "iconClass": "text-indigo-600", "thresholdLabel": "Negative-comment spike above baseline", "thresholdUnit": "%", "min": 5, "max": 50},
]


def settings_environment(db: Session) -> dict:
    return _reference_or(db, "settings_environment", {
        "environment": "LIVE", "apiHost": "NADIA API (PostgreSQL)", "schemaVersion": "Meta Graph API", "plan": current_workspace(db).plan,
    })


def settings_session(db: Session) -> dict:
    """The caller's real session (Settings → Security)."""
    from app.models import AuthSession

    from .auth import describe_device

    session = db.get(AuthSession, _actor_ctx(db).session_id)
    if session is None:
        raise NotFoundError("Session", "current")
    return {
        "device": describe_device(session.user_agent),
        "authMethod": "Email + password (Argon2id) · HttpOnly session cookie",
        "startedAt": session.created_at.astimezone(IST).strftime("%b %d, %Y, %I:%M %p IST"),
        "origin": session.ip_address or "Unknown",
    }


def notification_trigger_meta(db: Session) -> list:
    return _reference_or(db, "notification_trigger_meta", DEFAULT_TRIGGER_META)


# ========================================================================================== team


def _team_event(db: Session, title: str, summary: str, member: TeamMember, diff: list[dict[str, str]] | None = None) -> None:
    actor = session_member(db)
    record_activity(
        db, category="security", kind="Team Change", kind_icon="group", kind_tone="neutral", kind_icon_class="text-tertiary", title=title,
        summary=summary, narrative=f"{summary} Recorded by the NADIA API. No invitation email is sent and no identity provider is connected in this phase.",
        target={"label": member.name, "to": "/settings?tab=workspace", "module": "Workspace & Team"}, actor_id=actor.id,
        payload={"type": "TEAM_MEMBER_CHANGED", "member_id": member.id, "email": member.email, "access": ev(member.access)}, diff=diff,
    )


def _actor_ctx(db: Session):
    from .common import auth_context

    return auth_context(db)


def invite_member(db: Session, body: TeamInviteIn, *, settings: Settings) -> s.TeamInviteOut:
    """Creates a pending membership and a one-time invitation link (the route e-mails it when SMTP is configured)."""
    from .auth import create_invitation

    ctx = _actor_ctx(db)
    if not can_grant(ctx.role, body.access):
        raise ForbiddenError(f"Your role ({ctx.role}) cannot invite members as {body.access}.")
    if not settings.email_domain_allowed(body.email):
        from .auth import domain_message

        raise UnprocessableError(domain_message(settings, "be invited"), details={"field": "email"})
    ws = current_workspace(db)
    if db.scalar(select(TeamMember).where(TeamMember.workspace_id == ws.id, TeamMember.email == body.email)):
        raise ConflictError(f"{body.email} is already a member of this workspace.")
    position = (db.scalar(select(func.max(TeamMember.position)).where(TeamMember.workspace_id == ws.id)) or 0) + 1
    member = TeamMember(
        id=f"usr-{secrets.token_hex(4)}", workspace_id=ws.id, name=name_from_email(body.email), email=body.email,
        role=(body.role or "").strip() or "Invited collaborator", access=body.access, status="invited", last_active_label="Invite pending",
        position=position,
    )
    db.add(member)
    db.flush()
    token = create_invitation(db, settings, member=member, invited_by_member_id=ctx.member_id)
    _team_event(db, "Workspace Invitation Created", f"Invited {member.email} with {ev(member.access)} access.", member)
    base = member_out(member).model_dump()
    return s.TeamInviteOut(**base, invite_url=f"{settings.frontend_url.rstrip('/')}/accept-invite#token={token}",
                           invite_expires_in_hours=settings.invitation_ttl_hours)


def resend_invitation(db: Session, member_id: str, *, settings: Settings) -> s.TeamInviteOut:
    """P2-4: a new one-time link for a pending invitation. ``create_invitation`` replaces the stored invitation, so the
    previous link stops working at once; the expiry restarts."""
    from .auth import create_invitation

    ctx = _actor_ctx(db)
    member = _get_member(db, member_id)
    if member.workspace_id != current_workspace(db).id:
        raise NotFoundError("Team member", member_id)
    if member.status != "invited":
        raise ConflictError(f"{member.email} has no pending invitation to resend.")
    if not can_grant(ctx.role, ev(member.access)):
        raise ForbiddenError(f"Your role ({ctx.role}) cannot invite members as {ev(member.access)}.")
    token = create_invitation(db, settings, member=member, invited_by_member_id=ctx.member_id)
    _team_event(db, "Workspace Invitation Resent", f"Sent a new invitation link to {member.email}; the previous link no longer works.", member)
    base = member_out(member).model_dump()
    return s.TeamInviteOut(**base, invite_url=f"{settings.frontend_url.rstrip('/')}/accept-invite#token={token}",
                           invite_expires_in_hours=settings.invitation_ttl_hours)


def invitation_mail_context(db: Session, member_id: str) -> tuple[str, str]:
    """(workspace name, inviter name) for the invitation e-mail."""
    ctx = _actor_ctx(db)
    inviter = db.get(TeamMember, ctx.member_id) if ctx.member_id else None
    return current_workspace(db).name, (inviter.name if inviter else "A colleague")


def _get_member(db: Session, member_id: str) -> TeamMember:
    member = db.get(TeamMember, member_id)
    if member is None:
        raise NotFoundError("Team member", member_id)
    return member


def update_member_access(db: Session, member_id: str, body: TeamAccessIn) -> TeamMemberOut:
    ctx = _actor_ctx(db)
    member = _get_member(db, member_id)
    if ev(member.access) == "Owner":
        raise ConflictError("The workspace owner role cannot be changed.")
    if member.id == ctx.member_id:
        raise ForbiddenError("You cannot change your own role.")
    if not can_manage_member(ctx.role, ev(member.access)) or not can_grant(ctx.role, body.access):
        raise ForbiddenError(f"Your role ({ctx.role}) cannot change this member to {body.access}.")
    before = ev(member.access)
    member.access = body.access
    db.flush()
    _team_event(db, "Member Access Changed", f"Changed {member.name}'s access from {before} to {body.access}.", member,
                diff=[{"field": "Workspace access", "before": before, "after": body.access}])
    notification_events.role_changed(db, member_id=member.id, before=before, after=body.access)
    return member_out(member)


def approve_member(db: Session, member_id: str) -> TeamMemberOut:
    ctx = _actor_ctx(db)
    member = _get_member(db, member_id)
    if ev(member.status) != "pending":
        raise ConflictError("Only pending sign-up requests can be approved.")
    if not can_grant(ctx.role, ev(member.access)):
        raise ForbiddenError(f"Your role ({ctx.role}) cannot approve members as {ev(member.access)}.")
    member.status = "active"
    member.role = "Team member"
    member.last_active_label = "Never signed in"
    db.flush()
    _team_event(db, "Sign-up Approved", f"Approved {member.name} ({member.email}) as {ev(member.access)}.", member,
                diff=[{"field": "Membership", "before": "pending", "after": "active"}])
    return member_out(member)


def remove_member(db: Session, member_id: str) -> dict[str, str]:
    from .auth import revoke_sessions

    ctx = _actor_ctx(db)
    member = _get_member(db, member_id)
    if ev(member.access) == "Owner":
        raise ConflictError("The workspace owner cannot be removed.")
    if member.id == ctx.member_id:
        raise ForbiddenError("You cannot remove yourself.")
    if not can_manage_member(ctx.role, ev(member.access)):
        raise ForbiddenError(f"Your role ({ctx.role}) cannot remove a member with {ev(member.access)} access.")
    invited, pending = ev(member.status) == "invited", ev(member.status) == "pending"
    if pending:
        _team_event(db, "Sign-up Declined", f"Declined the sign-up request from {member.email}.", member)
    else:
        _team_event(db, "Invitation Revoked" if invited else "Member Removed",
                    f"Revoked the pending invitation for {member.email}." if invited else f"Removed {member.name} from the workspace.", member)
    if member.user_id:  # sign them out of this workspace immediately
        revoke_sessions(db, user_id=member.user_id, reason="membership_removed", workspace_id=member.workspace_id)
    user_id = member.user_id
    db.delete(member)
    db.flush()
    if pending and user_id:
        # A declined self sign-up never had access anywhere: drop the account too (unless it belongs to another
        # workspace), so the address can apply again. The membership count must see every workspace.
        workspace_id = db.info.pop(WORKSPACE_KEY, None)
        try:
            other = db.scalar(select(func.count()).select_from(TeamMember).where(TeamMember.user_id == user_id))
        finally:
            db.info[WORKSPACE_KEY] = workspace_id
        user = db.get(User, user_id) if not other else None
        if user is not None:
            db.delete(user)
            db.flush()
    return {"id": member_id}
