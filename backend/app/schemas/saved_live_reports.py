"""P2-3 saved live reports: ``/reports/saved-live``. Each generation is a run whose figures the server computed."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from app.schemas.base import ApiModel
from app.schemas.reports_live import LiveReportOut

RunStatus = Literal["queued", "generating", "ready", "no_data", "failed"]


class SavedLiveReportIn(ApiModel):
    title: str = Field(min_length=1, max_length=120)
    period_days: Literal[7, 28, 30, 90] = 28  # "Generate now" covers the last N complete days
    schedule: Literal["none", "weekly", "monthly"] = "none"  # scheduled runs cover the last complete week / month
    recipients: list[str] = Field(default_factory=list, max_length=20)  # e-mails of active workspace members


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


class ReportRunDetailOut(ReportRunOut):
    figures: LiveReportOut | None  # only for ready / no_data runs


class SavedLiveReportOut(ApiModel):
    id: str
    code: str
    title: str
    period_days: int
    schedule: Literal["none", "weekly", "monthly"]
    recipients: list[str]
    # the latest run's state; "scheduled" = no run yet, the first one is due when a period completes
    status: Literal["queued", "generating", "ready", "no_data", "failed", "scheduled"]
    created_by: str
    created_at: datetime
    latest_run: ReportRunOut | None
    runs: list[ReportRunOut]  # newest first (at most 20)
