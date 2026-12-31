"""Celery configuration and task registration (no broker needed)."""

from __future__ import annotations

import pytest

from app.worker.queue import (
    TASK_ADS_JOB, TASK_ADS_SCHEDULE, TASK_AGENTS_EXECUTE, TASK_ADS_OPERATIONS, TASK_CREDENTIALS_CHECK, TASK_AGENTS_RUN, TASK_AGENTS_TICK, TASK_AI_JOB, TASK_AI_SCHEDULE, TASK_FB_SCHEDULE, TASK_FB_SYNC_PAGE, TASK_MAINTENANCE, TASK_RUN_JOB,
    TASK_LIVE_REPORTS, TASK_NOTIFY_EMAIL, TASK_POST_CALENDAR, TASK_PRIVACY, TASK_REPORT_NOTIFICATIONS, TASK_SCHEDULE, build_celery, make_dispatcher,
)


def test_celery_is_configured_for_safe_redelivery_and_utc_scheduling():
    app = build_celery("redis://localhost:6379/0", tick_seconds=300, concurrency=2)
    conf = app.conf
    assert conf.task_acks_late and conf.task_reject_on_worker_lost and conf.worker_prefetch_multiplier == 1
    assert conf.timezone == "UTC" and conf.enable_utc
    assert conf.task_ignore_result  # job state lives in PostgreSQL
    assert conf.broker_transport_options["visibility_timeout"] > conf.task_time_limit
    schedule = {entry["task"]: entry["schedule"] for entry in conf.beat_schedule.values()}
    assert schedule == {TASK_SCHEDULE: 300.0, TASK_MAINTENANCE: 60.0, TASK_AI_SCHEDULE: 86400.0, TASK_ADS_SCHEDULE: 3600.0,
                        TASK_FB_SCHEDULE: 3600.0, TASK_AGENTS_TICK: 300.0, TASK_NOTIFY_EMAIL: 60.0, TASK_REPORT_NOTIFICATIONS: 3600.0,
                        TASK_CREDENTIALS_CHECK: 900.0,  # P1-20: credential revalidation tick (CREDENTIAL_CHECK_TICK_MINUTES)
                        TASK_ADS_OPERATIONS: 120.0,  # P0-2: operation lease reaper + read-only reconciliation
                        TASK_LIVE_REPORTS: 900.0,  # P2-3: schedule, generate and deliver saved live reports
                        TASK_PRIVACY: 3600.0,  # P0-5/P0-6: pending receipts; purges only when PRIVACY_PURGE_ENABLED
                        TASK_POST_CALENDAR: 120.0}  # post calendar: repeating posts into Meta's window, first comments


def test_no_dispatcher_without_a_broker():
    assert make_dispatcher(None) is None
    assert callable(make_dispatcher("redis://localhost:6379/0"))


def test_tasks_are_registered(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/x")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        tasks = pytest.importorskip("app.worker.tasks")
        registered = set(tasks.celery_app.tasks.keys())
        assert {TASK_RUN_JOB, TASK_SCHEDULE, TASK_MAINTENANCE, TASK_AI_JOB, TASK_AI_SCHEDULE, TASK_ADS_JOB, TASK_ADS_SCHEDULE,
                TASK_FB_SYNC_PAGE, TASK_FB_SCHEDULE, TASK_AGENTS_TICK, TASK_AGENTS_RUN, TASK_AGENTS_EXECUTE, TASK_NOTIFY_EMAIL, TASK_ADS_OPERATIONS,
                TASK_CREDENTIALS_CHECK, TASK_PRIVACY, TASK_REPORT_NOTIFICATIONS, TASK_POST_CALENDAR} <= registered
    finally:
        get_settings.cache_clear()
