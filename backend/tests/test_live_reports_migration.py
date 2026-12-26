"""P2-3 migration c4e6a8b0d2f5 (live saved reports): existing sample reports survive upgrade and downgrade unchanged,
the new constraints hold, a scheduled period has at most one run, and downgrade refuses while live reports exist."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Report, ReportRun

from .conftest import DEV_WORKSPACE, alembic_config

PREVIOUS = "b7e2d4f6a8c1"
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)


def live_report(report_id: str, **overrides) -> Report:
    values = dict(
        id=report_id, workspace_id=DEV_WORKSPACE, code=report_id.upper(), title="Live summary", type="executive_summary",
        scope="account", source="live", account_id=None, period_days=28, period_start=date(2026, 11, 22),
        period_end=date(2026, 12, 19), metrics=[], sections=[], compare_baseline=False, formats=["csv"], schedule="none",
        recipients=[], status="queued", icon="summarize", generated_at=NOW, generated_label="Not generated yet",
        created_by="Test", is_demo=False,
    )
    values.update(overrides)
    return Report(**values)


def _sample_reports(engine) -> list[tuple]:
    with engine.connect() as c:
        return [tuple(r) for r in c.execute(text("SELECT id, workspace_id, account_id, status, is_demo FROM reports ORDER BY id"))]


def test_constraints_keep_sample_and_live_reports_apart(db_session):
    sample = db_session.scalars(select(Report).limit(1)).first()
    assert sample is not None and str(getattr(sample.source, "value", sample.source)) == "sample" and sample.account_id
    for bad in (dict(account_id=sample.account_id),  # a live report never points at the sample accounts table
                dict(period_days=14),  # only the supported periods
                dict(period_days=None),
                dict(source="sample")):  # a sample report needs its sample account
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.add(live_report("rep_bad", **bad))
            db_session.flush()
    db_session.add(live_report("rep_live_ok"))
    db_session.flush()


def test_a_scheduled_period_has_at_most_one_run(db_session):
    db_session.add(live_report("rep_live_runs", schedule="weekly"))
    db_session.flush()

    def run(run_id: str, trigger: str, key: str | None) -> ReportRun:
        return ReportRun(id=run_id, workspace_id=DEV_WORKSPACE, report_id="rep_live_runs", trigger=trigger, period_key=key,
                         period_from=date(2026, 12, 7), period_to=date(2026, 12, 13), status="queued")

    db_session.add_all([run("run_1", "schedule", "2026-W50"), run("run_m1", "manual", None), run("run_m2", "manual", None)])
    db_session.flush()  # any number of manual runs
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(run("run_2", "schedule", "2026-W50"))
        db_session.flush()
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(run("run_3", "schedule", None))  # a scheduled run always names its period
        db_session.flush()


def test_upgrade_and_downgrade_keep_sample_reports_and_refuse_to_drop_live_ones(engine, db_url):
    """Runs on committed data: leaves the schema at head with the seed intact."""
    cfg = alembic_config(db_url)
    before = _sample_reports(engine)
    assert before, "the seed has sample reports"

    command.downgrade(cfg, PREVIOUS)
    assert _sample_reports(engine) == before
    command.upgrade(cfg, "head")
    assert _sample_reports(engine) == before
    with engine.connect() as c:
        assert set(c.execute(text("SELECT DISTINCT source FROM reports")).scalars()) == {"sample"}
        assert c.execute(text("SELECT count(*) FROM reports WHERE period_days IS NOT NULL")).scalar() == 0

    with Session(engine) as s, s.begin():
        s.add(live_report("rep_live_mig"))
    try:
        with pytest.raises(RuntimeError, match="live saved report"):
            command.downgrade(cfg, PREVIOUS)
        with engine.connect() as c:  # nothing was changed: still at head, the live report is still there
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() != PREVIOUS
            assert c.execute(text("SELECT count(*) FROM reports WHERE id = 'rep_live_mig'")).scalar() == 1
    finally:
        with Session(engine) as s, s.begin():
            s.execute(text("DELETE FROM reports WHERE id = 'rep_live_mig'"))
    command.downgrade(cfg, PREVIOUS)
    command.upgrade(cfg, "head")
    assert _sample_reports(engine) == before
