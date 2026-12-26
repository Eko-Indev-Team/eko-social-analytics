"""P2-3 saved live reports (``/reports/saved-live``): live workspaces only, server-computed figures stored on each run,
honest states (ready / no_data / failed, bounded retries), exports from the stored figures, ownership. Meta is never
called; synthetic rows are stored the way the syncs store them."""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import Report, ReportRun, TeamMember
from app.services import dashboard_live, reports_live, saved_live_reports

from .conftest import DEV_WORKSPACE, api
from .test_dashboard_accuracy import D_FROM, D_TO, NOW, _fb_day, _page, _seed, live  # noqa: F401 — fixture
from .test_isolation import OTHER, other_workspace  # noqa: F401 — fixture
from .test_live_reports_migration import live_report as live_report_row

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(dashboard_live, "_now", lambda: NOW.astimezone(dashboard_live.timezone.utc))
    monkeypatch.setattr(saved_live_reports, "utcnow", lambda: NOW.astimezone(dashboard_live.timezone.utc))


def _member_email(connection) -> str:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        return s.scalar(select(TeamMember.email).where(TeamMember.workspace_id == DEV_WORKSPACE, TeamMember.status == "active")
                        .order_by(TeamMember.id))


def _create(client, **body) -> dict:
    r = client.post(api("/reports/saved-live"), json={"title": "Weekly performance", "periodDays": 28, **body})
    assert r.status_code == 201, r.text
    return r.json()


def _seed_page(live_conn, engagements: int = 10) -> None:
    def seed(s):
        _page(s, "fbp_saved", "Synthetic Page")
        for i in range(28):
            _fb_day(s, "fbp_saved", D_FROM + timedelta(days=i), engagements=engagements)
    _seed(live_conn, seed)


def test_create_generates_server_figures_equal_to_the_live_report(client, live, fixed_now):
    _seed_page(live)
    saved = _create(client)
    assert saved["status"] == "ready" and saved["code"].startswith("#LIVE-") and saved["periodDays"] == 28
    run = saved["latestRun"]
    assert (run["trigger"], run["status"], run["attempts"]) == ("manual", "ready", 1)
    assert (run["periodFrom"], run["periodTo"]) == (D_FROM.isoformat(), D_TO.isoformat())
    detail = client.get(api(f"/reports/saved-live/{saved['id']}/runs/{run['id']}")).json()
    live_now = client.get(api("/reports/live?days=28")).json()
    # the stored figures are Batch 14's calculation for the same dates (generated_at aside)
    for key in ("organic", "ads", "leads", "sources", "period", "status"):
        assert detail["figures"][key] == live_now[key], key
    fb = next(o for o in detail["figures"]["organic"] if o["platform"] == "facebook")
    assert fb["interactions"]["value"] == 280


def test_nothing_synced_is_no_data_without_figures_in_the_csv(client, live, fixed_now):
    saved = _create(client)
    assert saved["status"] == "no_data"
    run_id = saved["latestRun"]["id"]
    detail = client.get(api(f"/reports/saved-live/{saved['id']}/runs/{run_id}")).json()
    assert detail["figures"]["status"] == "no_data"
    r = client.get(api(f"/reports/saved-live/{saved['id']}/runs/{run_id}/csv"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    filled = [row for row in rows if row["value"] != ""]
    # Organic and ads figures are blank (never 0). Only leads have values: counts of NADIA's own lead records, which are
    # genuinely zero here and reported as such (Batch 14).
    assert filled and {(row["section"], row["status"]) for row in filled} == {("leads", "reported")}
    assert not any(row["section"].startswith(("organic", "ads")) and row["value"] != "" for row in rows)


def test_csv_is_the_stored_figures_not_a_recalculation(client, live, fixed_now):
    _seed_page(live, engagements=10)
    saved = _create(client)
    run_id = saved["latestRun"]["id"]
    live.execute(text("UPDATE facebook_page_daily SET engagements = 10000 WHERE page_id = 'fbp_saved'"))  # data changes later
    rows = list(csv.DictReader(io.StringIO(client.get(api(f"/reports/saved-live/{saved['id']}/runs/{run_id}/csv")).text)))
    inter = next(r for r in rows if r["section"] == "organic_facebook" and r["metric"] == "interactions")
    assert inter["value"] == "280"


def test_xlsx_download_is_the_csv_as_a_workbook(client, live, fixed_now):
    from openpyxl import load_workbook
    _seed_page(live, engagements=10)
    saved = _create(client)
    base = api(f"/reports/saved-live/{saved['id']}/runs/{saved['latestRun']['id']}")
    r = client.get(base + "/xlsx")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml")
    assert 'filename="nadia-live-' in r.headers["content-disposition"] and r.headers["content-disposition"].endswith('.xlsx"')
    sheet = load_workbook(io.BytesIO(r.content))["Report"]
    from_xlsx = [["" if v is None else str(v) for v in row] for row in sheet.iter_rows(values_only=True)]
    assert from_xlsx == list(csv.reader(io.StringIO(client.get(base + "/csv").text)))


def test_demo_workspace_cannot_create_or_generate_and_sample_reports_stay_sample(client, connection):
    r = client.post(api("/reports/saved-live"), json={"title": "x", "periodDays": 28})
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "demo_workspace"
    sample_ids = {x["id"] for x in client.get(api("/reports")).json()}
    assert sample_ids and client.get(api("/reports/saved-live")).json() == []
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert set(s.scalars(select(Report.source)).all()) == {"sample"}
    any_sample = next(iter(sample_ids))
    assert client.get(api(f"/reports/saved-live/{any_sample}")).status_code == 404  # a sample report is never a live one


def test_validation_recipients_must_be_members_and_periods_are_fixed(client, live, fixed_now):
    assert client.post(api("/reports/saved-live"), json={"title": "x", "periodDays": 14}).status_code == 422
    assert client.post(api("/reports/saved-live"), json={"title": "", "periodDays": 28}).status_code == 422
    r = client.post(api("/reports/saved-live"), json={"title": "x", "periodDays": 28, "recipients": ["stranger@example.com"]})
    assert r.status_code == 422 and r.json()["error"]["details"]["unknown"] == ["stranger@example.com"]
    email = _member_email(live)
    saved = _create(client, schedule="weekly", recipients=[email.upper(), email])
    assert saved["recipients"] == [email.lower()] and saved["schedule"] == "weekly"
    upd = client.put(api(f"/reports/saved-live/{saved['id']}"), json={"title": "Monthly", "periodDays": 90, "schedule": "monthly"})
    assert upd.status_code == 200 and (upd.json()["title"], upd.json()["periodDays"], upd.json()["schedule"]) == ("Monthly", 90, "monthly")


def test_generate_now_adds_a_run_and_delete_removes_runs(client, live, fixed_now):
    saved = _create(client)
    r = client.post(api(f"/reports/saved-live/{saved['id']}/runs"))
    assert r.status_code == 201 and r.json()["status"] == "no_data"
    assert len(client.get(api(f"/reports/saved-live/{saved['id']}")).json()["runs"]) == 2
    assert client.delete(api(f"/reports/saved-live/{saved['id']}")).status_code == 204
    assert client.get(api(f"/reports/saved-live/{saved['id']}")).status_code == 404
    with Session(bind=live, join_transaction_mode="create_savepoint") as s:
        assert s.scalar(select(ReportRun.id).where(ReportRun.report_id == saved["id"])) is None


def test_another_workspaces_saved_report_and_runs_are_not_found(client, live, other_workspace, fixed_now):
    with Session(bind=live, join_transaction_mode="create_savepoint") as s:
        s.add(live_report_row("rep_other_live", workspace_id=OTHER, code="#LIVE-OTHER"))
        s.flush()
        s.add(ReportRun(id="run_other", workspace_id=OTHER, report_id="rep_other_live", trigger="manual",
                        period_from=D_FROM, period_to=D_TO, status="ready", figures={"x": 1}))
        s.commit()
    assert all(x["id"] != "rep_other_live" for x in client.get(api("/reports/saved-live")).json())
    for method, path in [("get", "/reports/saved-live/rep_other_live"), ("put", "/reports/saved-live/rep_other_live"),
                         ("delete", "/reports/saved-live/rep_other_live"), ("post", "/reports/saved-live/rep_other_live/runs"),
                         ("get", "/reports/saved-live/rep_other_live/runs/run_other"),
                         ("get", "/reports/saved-live/rep_other_live/runs/run_other/csv"),
                         ("get", "/reports/saved-live/rep_other_live/runs/run_other/xlsx")]:
        kw = {"json": {"title": "x", "periodDays": 28}} if method == "put" else {}
        assert getattr(client, method)(api(path), **kw).status_code == 404, (method, path)
    mine = _create(client)  # a run id from another report is not found under mine
    assert client.get(api(f"/reports/saved-live/{mine['id']}/runs/run_other")).status_code == 404


def test_viewer_cannot_change_saved_live_reports(viewer_client, live, fixed_now):
    viewer = viewer_client
    assert viewer.post(api("/reports/saved-live"), json={"title": "x", "periodDays": 28}).status_code == 403


def test_a_failing_calculation_is_retried_then_failed_and_never_ready(client, live, fixed_now, monkeypatch):
    saved = _create(client)
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        raise RuntimeError("database went away")
    monkeypatch.setattr(reports_live, "live_report", boom)
    r = client.post(api(f"/reports/saved-live/{saved['id']}/runs"))
    run = r.json()
    assert (run["status"], run["attempts"], run["figures"]) == ("queued", 1, None)  # will be retried by the worker
    assert "database went away" not in (run["error"] or "")  # internal detail is not shown
    now = NOW.astimezone(dashboard_live.timezone.utc)
    with Session(bind=live, join_transaction_mode="create_savepoint") as s:
        from app.core.tenancy import bind_workspace
        bind_workspace(s, DEV_WORKSPACE)
        row = s.get(ReportRun, run["id"])
        for _ in range(5):
            saved_live_reports.process_run(s, row, now=now)
        assert (row.status, row.attempts, row.figures) == ("failed", saved_live_reports.MAX_ATTEMPTS, None)
        s.commit()
    assert calls["n"] == saved_live_reports.MAX_ATTEMPTS
    assert client.get(api(f"/reports/saved-live/{saved['id']}")).json()["status"] == "failed"
    assert client.get(api(f"/reports/saved-live/{saved['id']}/runs/{run['id']}/csv")).status_code == 409


def test_a_stuck_run_is_requeued_then_failed(live, fixed_now):
    from app.core.tenancy import bind_workspace
    now = NOW.astimezone(dashboard_live.timezone.utc)
    with Session(bind=live, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(live_report_row("rep_stuck"))
        s.flush()
        s.add(ReportRun(id="run_stuck", workspace_id=DEV_WORKSPACE, report_id="rep_stuck", trigger="manual", period_from=D_FROM,
                        period_to=D_TO, status="generating", attempts=1, started_at=now - timedelta(minutes=30)))
        s.add(ReportRun(id="run_fresh", workspace_id=DEV_WORKSPACE, report_id="rep_stuck", trigger="manual", period_from=D_FROM,
                        period_to=D_TO, status="generating", attempts=1, started_at=now - timedelta(minutes=2)))
        s.flush()
        assert saved_live_reports.requeue_stuck(s, now=now) == 1
        assert (s.get(ReportRun, "run_stuck").status, s.get(ReportRun, "run_fresh").status) == ("queued", "generating")
        s.get(ReportRun, "run_stuck").status, s.get(ReportRun, "run_stuck").attempts = "generating", 3
        s.flush()
        saved_live_reports.requeue_stuck(s, now=now)
        assert s.get(ReportRun, "run_stuck").status == "failed"
        s.rollback()


def test_explicit_period_dates_are_inclusive_in_the_workspace_timezone(live, fixed_now):
    from app.core.tenancy import bind_workspace
    _seed_page(live, engagements=1)
    _seed(live, lambda s: _fb_day(s, "fbp_saved", D_FROM - timedelta(days=1), engagements=500))  # the day before
    with Session(bind=live, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        p = dashboard_live.period_between(s, date(2026, 12, 1), date(2026, 12, 7))
        assert (p.days, p.date_from, p.date_to) == (7, date(2026, 12, 1), date(2026, 12, 7))
        out = reports_live.live_report(s, days=p.days, now=NOW, period=p)
        fb = next(o for o in out.organic if o.platform == "facebook")
        assert fb.interactions.value == 7  # 1 Dec..7 Dec, both ends included, nothing from outside
        with pytest.raises(ValueError):
            dashboard_live.period_between(s, date(2026, 12, 7), date(2026, 12, 1))
        s.rollback()


def test_attachment_choice_is_saved_and_validated(client, live, fixed_now):
    saved = _create(client, attachments="both")
    assert saved["attachments"] == "both"
    r = client.put(api(f"/reports/saved-live/{saved['id']}"), json={"title": "x", "periodDays": 28, "attachments": "xlsx"})
    assert r.status_code == 200 and r.json()["attachments"] == "xlsx"
    assert client.put(api(f"/reports/saved-live/{saved['id']}"), json={"title": "x", "periodDays": 28, "attachments": "pdf"}).status_code == 422
    assert _create(client)["attachments"] == "none"
    detail = client.get(api(f"/reports/saved-live/{saved['id']}/runs/{saved['latestRun']['id']}")).json()
    assert detail["email"] is None  # a manual run queues no delivery e-mail
