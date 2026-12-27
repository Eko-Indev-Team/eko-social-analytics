"""P2-3 saved live reports: ``/reports/saved-live``. Each generation is a run whose figures the server computed."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from app.schemas.base import ApiModel
from app.schemas.reports_live import LiveReportOut

RunStatus = Literal["queued", "generating", "ready", "no_data", "failed"]
AttachmentFormat = Literal["none", "csv", "xlsx", "both"]


class SavedLiveReportIn(ApiModel):
    title: str = Field(min_length=1, max_length=120)
    period_days: Literal[7, 28, 30, 90] = 28  # "Generate now" covers the last N complete days
    schedule: Literal["none", "weekly", "monthly"] = "none"  # scheduled runs cover the last complete week / month
    recipients: list[str] = Field(default_factory=list, max_length=20)  # e-mails of active workspace members
    # files attached to scheduled delivery e-mails (the stored run, never a recalculation); "none" = link only
    attachments: AttachmentFormat = "none"


class ReportRunOut(ApiModel):
    id: str
    trigger: Literal["manual", "schedule"]
    period_key: str | None
    period_from: date
    period_to: date
    status: RunStatus
    attempts: int
    error: str | None
    requested_by: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    notified_at: datetime | None


class RunEmailOut(ApiModel):
    """The run's delivery e-mails as the outbox records them. ``sent`` counts only messages the SMTP server accepted;
    ``attachments_sent`` only those accepted with files attached."""
    pending: int
    sent: int
    failed: int
    attachments_sent: int
    attachments_left_out: dict[str, int]  # reason (too_large, figures_changed, ...) -> messages sent without files


class ReportRunDetailOut(ReportRunOut):
    figures: LiveReportOut | None  # only for ready / no_data runs
    email: RunEmailOut | None = None  # None: no delivery e-mail was queued for this run


class SavedLiveReportOut(ApiModel):
    id: str
    code: str
    title: str
    period_days: int
    schedule: Literal["none", "weekly", "monthly"]
    recipients: list[str]
    attachments: AttachmentFormat
    # the latest run's state; "scheduled" = no run yet, the first one is due when a period completes
    status: Literal["queued", "generating", "ready", "no_data", "failed", "scheduled"]
    created_by: str
    created_at: datetime
    latest_run: ReportRunOut | None
    runs: list[ReportRunOut]  # newest first (at most 20)
