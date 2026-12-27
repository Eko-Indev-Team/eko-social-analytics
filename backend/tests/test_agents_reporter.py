"""``reporter`` (Team D): deterministic report numbers from NADIA's own tables, due slots, email to internal recipients only,
spend in a period from the reporter's own observations, the weekly week-over-week + Friday win, the tracker Google Sheet
through a fake Sheets API (append, update, undo), the preview endpoint, not-configured paths and isolation."""

from __future__ import annotations

import base64
import json
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import runner, tools_reporting
from app.agents.base import AgentContext
from app.agents.reporter import DAYS, Reporter, due_kinds, render
from app.agents.tools import ToolError, get_tool
from app.core.tenancy import bind_workspace
from app.models import (
    AdsLead,
    AdsMetaAd,
    AgentAction,
    AgentRun,
    Campaign,
    Lead,
    NotificationPreference,
    TeamMember,
    Workspace,
    WorkspaceSettings,
)
from app.services.common import IST, utcnow

from .conftest import DEV_WORKSPACE, api, make_settings

SHEET_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


@pytest.fixture
def settings(db_url):
    return make_settings(db_url, smtp_host="smtp.test", smtp_from="NADIA <nadia@eko.co.in>", notifications_email_enabled=True)


TEAM = ("owner@eko.co.in", "team@eko.co.in", "boss@eko.co.in")


@pytest.fixture
def team(ws):
    """P2-2: reports are e-mailed only in a live workspace, only to active members who switched e-mail on themselves."""
    ws.execute(Workspace.__table__.update().where(Workspace.id == DEV_WORKSPACE).values(is_demo=False))
    ws.execute(WorkspaceSettings.__table__.update().where(WorkspaceSettings.workspace_id == DEV_WORKSPACE).values(is_demo=False))
    ws.execute(TeamMember.__table__.update().where(TeamMember.id == "usr-mansi").values(is_demo=False))
    for n, email in enumerate(TEAM):
        ws.add(TeamMember(id=f"usr-rep-{n}", workspace_id=DEV_WORKSPACE, name=f"Reader {n}", email=email, role="Analyst", access="Viewer",
                          status="active", last_active_label="now", is_demo=False))
    ws.flush()
    for member_id in ("usr-mansi", *(f"usr-rep-{n}" for n in range(len(TEAM)))):
        ws.add(NotificationPreference(member_id=member_id, workspace_id=DEV_WORKSPACE, categories={}, email_enabled=True))
    ws.flush()
    return TEAM


@pytest.fixture
def mails(monkeypatch):
    sent: list[dict] = []

    def fake_send(settings, *, to, subject, text, html_body=None, raise_errors=False):
        sent.append({"to": to, "subject": subject, "text": text, "html": html_body})
        return True

    monkeypatch.setattr("app.services.mailer.send_email", fake_send)
    return sent


def today_at(hour: int, minute: int = 0, days: int = 0) -> datetime:
    local = utcnow().astimezone(IST) + timedelta(days=days)
    return local.replace(hour=hour, minute=minute, second=0, microsecond=0)


def not_weekly_day(now: datetime) -> str:
    """A weekly-report day other than ``now``'s, so a daily-only test never also gets the weekly report (AGENTS-T-1)."""
    return DAYS[(now.weekday() + 1) % 7]


def meta_time(at: datetime) -> str:
    return at.astimezone(IST).strftime("%Y-%m-%dT%H:%M:%S+0530")


def _enable(ws, **settings):
    """Turn the reporter on, with the weekly report off unless a test turns it on. ``today_at`` follows the real clock, and the
    weekly slot (Fri 17:00 IST by default) would also be due in the 19:10 runs on a Friday and in the daily test's 18:00
    "yesterday" run on a Saturday, so those tests would pass or fail by the weekday they run on."""
    row = runner.ensure_agents(ws, DEV_WORKSPACE)["reporter"]
    row.enabled = True
    row.settings = {**(row.settings or {}), "weeklyEnabled": False, **settings}
    ws.flush()
    return row


def _run(ws, settings, now, trigger="schedule"):
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "reporter", now=now, trigger=trigger)
    assert run.status == "succeeded", run.error
    return run, list(ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id).order_by(AgentAction.kind)))


def _ad(ws, ad_id="ad_rep_1", spend=1000.0, fb=600.0, ig=400.0, name="SBI CSP – Hindi reel"):
    ad = AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id=ad_id, campaign_id=f"c-{ad_id}", status="ACTIVE", channel="lead_form", ad_name=name,
                   metrics={"spend": spend}, breakdowns={"platform": [{"publisher_platform": "facebook", "spend": fb},
                                                                      {"publisher_platform": "instagram", "spend": ig}]},
                   last_seen_at=utcnow())
    ws.add(ad)
    ws.flush()
    return ad


def _ad_lead(ws, n, at, platform, status="needs_info", ad_id="ad_rep_1", workspace=DEV_WORKSPACE):
    ws.add(AdsLead(workspace_id=workspace, meta_lead_id=f"ml_{workspace}_{n}", ad_id=ad_id, created_time=meta_time(at), platform=platform,
                   qualification_status=status))
    ws.flush()


def _ig_lead(ws, n, at, status=None):
    campaign = ws.scalar(select(Campaign.id).limit(1))
    ws.add(Lead(id=f"lead_rep_{n}", workspace_id=DEV_WORKSPACE, campaign_id=campaign, name="Real lead", handle=f"real_lead_{n}", location="Gorakhpur",
                score=50, status="new", source="comment", last_contact_label="today", first_message="Interested", is_demo=False,
                qualification_status=status, created_at=at))
    ws.flush()


# ------------------------------------------------------------------------------------------------ pure logic
def test_due_slots():
    cfg = {"dailyEnabled": True, "dailyAt": "19:00", "weeklyEnabled": True, "weeklyDay": "fri", "weeklyAt": "17:00"}
    friday = datetime.fromisoformat("2026-12-04T17:30:00+05:30")
    assert due_kinds(cfg, friday, "schedule", set()) == [("weekly", "report:weekly:2026-W49")]
    later = datetime.fromisoformat("2026-12-04T19:05:00+05:30")
    assert [k for k, _ in due_kinds(cfg, later, "schedule", {"report:weekly:2026-W49"})] == ["daily"]
    assert due_kinds(cfg, later, "schedule", {"report:weekly:2026-W49", "report:daily:2026-12-04"}) == []
    # Friday evening with neither report sent yet: both are due (the case AGENTS-T-1 hit on a real Friday).
    assert due_kinds(cfg, later, "schedule", set()) == [("daily", "report:daily:2026-12-04"), ("weekly", "report:weekly:2026-W49")]
    assert due_kinds(cfg, datetime.fromisoformat("2026-12-03T10:00:00+05:30"), "schedule", set()) == []
    manual = due_kinds(cfg, datetime.fromisoformat("2026-12-03T10:00:00+05:30"), "manual", set())
    assert manual == [("daily", "report:daily:2026-12-03:manual:1000")]


def test_golden_cases_pass():
    agent = Reporter()
    for case in agent.golden_cases():
        actions = agent.plan(None, case["input"])
        expected, fps = case["expected"], [a.fingerprint for a in actions]
        if "maxActions" in expected:
            assert len(actions) <= expected["maxActions"], case["name"]
        for fp in expected.get("fingerprints", []):
            assert fp in fps, case["name"]


def test_tools_risk_and_approval():
    email, sheet = get_tool("send_email_report"), get_tool("update_tracker_sheet")
    assert not email.requires_approval and email.risk == "low" and email.undo is None
    assert sheet.requires_approval and sheet.undo is not None


def test_template_placeholders_and_sections_off():
    agent = Reporter()
    report = agent.golden_cases()[2]["input"]["reports"]["weekly"]
    out = render(report, {"template": "Hi <team>, {Report} for {period}:\n\n{sections}\n\n{friday_win} {unknown}", "language": "both",
                          "sections": {"topPosts": False, "facebookPage": False}})
    assert "&lt;team&gt;" in out["html"] and "<team>" in out["text"]  # template text is escaped in HTML
    assert "{unknown}" in out["text"]  # unknown placeholders are left alone
    assert "Friday win: 12 leads" in out["text"] and "शुक्रवार" in out["text"]
    assert "Top posts" not in out["text"] and "Facebook Page growth" not in out["text"] and "Top ads" in out["html"]
    assert out["subject"].startswith("NADIA weekly report")


# ---------------------------------------------------------------------------------------------- agent runs
def test_smtp_missing_skips_the_run(ws, db_url):
    _enable(ws)
    run = runner.run_agent(ws, make_settings(db_url), DEV_WORKSPACE, "reporter", now=today_at(19, 10))
    assert run.status == "skipped_not_configured" and "smtp" in run.error


def test_not_due_sends_nothing_and_records_no_spend(ws, settings, mails):
    _enable(ws)
    _ad(ws)
    run, actions = _run(ws, settings, today_at(10))
    assert actions == [] and mails == []
    assert "spendObservation" not in run.context_snapshot  # the ads_watchdog alone records spend readings (2026-12-25)
    assert "No report is due now." in run.context_snapshot["notes"]


def _spend_reading(ws, at: datetime, total: float, fb: float, ig: float, *, agent_key: str = "ads_watchdog") -> None:
    """A spend reading as the ads_watchdog records it in its run snapshot."""
    ws.add(AgentRun(id=f"run_spend_{agent_key}_{int(at.timestamp())}", agent_key=agent_key, trigger="schedule", status="succeeded",
                    started_at=at, finished_at=at,
                    context_snapshot={"spendObservation": {"at": at.isoformat(), "total": total, "facebook": fb, "instagram": ig}}))
    ws.flush()


def test_daily_report_numbers_and_email(ws, settings, mails, team):
    _enable(ws, recipients=["owner@eko.co.in", "Team@Eko.co.in"], weeklyDay=not_weekly_day(today_at(19, 10)))
    _ad(ws, spend=1000.0, fb=600.0, ig=400.0)
    _spend_reading(ws, today_at(18, days=-1), 1000.0, 600.0, 400.0)  # yesterday 18:00 IST: the ads_watchdog's reading is the baseline
    ws.execute(AdsMetaAd.__table__.update().where(AdsMetaAd.ad_id == "ad_rep_1").values(
        metrics={"spend": 1500.0}, breakdowns={"platform": [{"publisher_platform": "facebook", "spend": 900.0},
                                                           {"publisher_platform": "instagram", "spend": 600.0}]}))
    now = today_at(19, 10)
    _ad_lead(ws, 1, now - timedelta(hours=2), "facebook", "sbi_strong")
    _ad_lead(ws, 2, now - timedelta(hours=3), "facebook")
    _ad_lead(ws, 3, now - timedelta(hours=4), "instagram", "esaf_strong")
    _ad_lead(ws, 4, now - timedelta(days=2), "instagram")  # not today
    _ig_lead(ws, 1, now - timedelta(hours=1))
    run, actions = _run(ws, settings, now)
    assert [a.kind for a in actions] == ["send_email_report"]  # no sheet configured
    email = actions[0]
    assert email.status == "done" and email.autonomy_level == 2  # low risk at L2 → sent automatically
    report = run.context_snapshot["reports"]["daily"]
    assert report["leads"]["total"] == 4 and report["leads"]["byPlatform"] == {"facebook": 2, "instagram": 2, "unknown": 0}
    assert report["leads"]["byOrigin"] == {"Facebook lead form": 2, "Instagram comment": 1, "Instagram lead form": 1}
    assert report["leads"]["qualified"] == {"total": 2, "sbiStrong": 1, "esafStrong": 1}
    assert report["spend"]["period"] == {"total": 500.0, "facebook": 300.0, "instagram": 200.0}
    assert report["spend"]["periodCpl"] == {"facebook": 150.0, "instagram": 200.0}
    assert report["topAds"][0]["leads"] == 3
    assert "Tracker sheet not updated" in " ".join(run.context_snapshot["notes"])
    assert sorted(m["to"] for m in mails) == ["owner@eko.co.in", "team@eko.co.in"]
    assert mails[0]["subject"].startswith("NADIA daily report") and "<table" in mails[0]["html"] and "LEADS" in mails[0]["text"]
    assert "₹500.00" in mails[0]["text"]
    # Same day again: already sent.
    _run2, again = _run(ws, settings, now + timedelta(minutes=30))
    assert again == []


def test_weekly_report_day_evening_sends_daily_and_weekly(ws, db_url, mails, team):
    settings = make_settings(db_url, smtp_host="smtp.test", smtp_from="nadia@eko.co.in", notifications_email_enabled=True)
    now = today_at(19, 10)
    _enable(ws, recipients=["owner@eko.co.in"], weeklyEnabled=True, weeklyDay=DAYS[now.weekday()], weeklyAt="17:00",
            dailyAt="19:00")  # _enable leaves the weekly report off unless a test turns it on
    run, actions = _run(ws, settings, now)
    assert sorted(a.fingerprint.split(":")[1] for a in actions) == ["daily", "weekly"]
    assert {a.kind for a in actions} == {"send_email_report"}
    assert set(run.context_snapshot["reports"]) == {"daily", "weekly"}


def test_recipients_restricted_to_the_allowed_domain(ws, db_url, mails, team):
    settings = make_settings(db_url, smtp_host="smtp.test", smtp_from="nadia@eko.co.in", allowed_email_domains=["eko.co.in"],
                             notifications_email_enabled=True)
    _enable(ws, recipients=["boss@eko.co.in", "someone@gmail.com"], weeklyDay=not_weekly_day(today_at(19, 10)))
    run, actions = _run(ws, settings, today_at(19, 10))
    assert actions[0].payload["recipients"] == ["boss@eko.co.in"]
    assert "outside the allowed email domain" in " ".join(run.context_snapshot["notes"])
    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow())
    with pytest.raises(ToolError, match="internal team addresses"):
        get_tool("send_email_report").run(ctx, {**actions[0].payload, "recipients": ["someone@gmail.com"]})


def test_weekly_report_has_week_over_week_and_friday_win(ws, settings, mails, team):
    now = today_at(17, 30)
    _enable(ws, weeklyEnabled=True, weeklyDay=DAYS[now.weekday()], dailyAt="23:59")  # due today, whatever the weekday
    _ad(ws)
    _ad_lead(ws, 1, now - timedelta(days=1), "facebook")
    _ad_lead(ws, 2, now - timedelta(days=2), "instagram", "sbi_strong")
    _ad_lead(ws, 3, now - timedelta(days=9), "facebook")  # last week
    run, actions = _run(ws, settings, now)
    assert [a.fingerprint.split(":")[1] for a in actions] == ["weekly"]
    report = run.context_snapshot["reports"]["weekly"]
    assert report["leads"]["total"] == 2 and report["previousLeads"]["total"] == 1
    text = mails[0]["text"]
    assert "Friday win: 2 leads this week (+1 vs last week), 1 qualified" in text and "Last week: 1" in text


def test_manual_run_sends_now_under_its_own_fingerprint(ws, settings, mails, team):
    _enable(ws)
    _run_, actions = _run(ws, settings, today_at(9, 15), trigger="manual")
    assert actions[0].fingerprint.endswith(":manual:0915") and len(mails) >= 1


def test_tracker_sheet_append_update_undo_with_fake_sheets_api(ws, db_url, tmp_path, monkeypatch, mails, team):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    sa = tmp_path / "sa.json"
    sa.write_text(json.dumps({"type": "service_account", "client_email": "nadia@test.iam.gserviceaccount.com", "private_key": pem,
                              "private_key_id": "k1"}), encoding="utf-8")
    settings = make_settings(db_url, smtp_host="smtp.test", smtp_from="nadia@eko.co.in", google_sheets_service_account_json=str(sa),
                             notifications_email_enabled=True)
    sheet: dict[str, list[list]] = {"rows": []}
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.host == "oauth2.googleapis.com":
            assertion = parse_qs(request.content.decode())["assertion"][0]
            head, claims, sig = assertion.split(".")
            pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
            key.public_key().verify(pad(sig), f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
            assert json.loads(pad(claims))["scope"] == "https://www.googleapis.com/auth/spreadsheets"
            return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3600})
        assert request.headers["Authorization"] == "Bearer ya29.test" and SHEET_ID in request.url.path
        path = request.url.path
        if request.method == "GET" and path.endswith("A%3AA") or path.endswith("A:A"):
            return httpx.Response(200, json={"values": [[r[0]] for r in sheet["rows"]]})
        if request.method == "GET":
            line = int(path.rsplit("A", 1)[-1].split("%3A")[0].split(":")[0])
            return httpx.Response(200, json={"values": [sheet["rows"][line - 1]]})
        if path.endswith(":append"):
            values = json.loads(request.content)["values"]
            start = len(sheet["rows"]) + 1
            sheet["rows"].extend(values)
            return httpx.Response(200, json={"updates": {"updatedRange": f"'NADIA tracker'!A{start}:Q{start + len(values) - 1}"}})
        if path.endswith(":clear"):
            sheet["rows"] = []
            return httpx.Response(200, json={})
        if request.method == "PUT":
            body = json.loads(request.content)
            line = int(body["range"].split("!A")[1].split(":")[0])
            sheet["rows"][line - 1] = body["values"][0]
            return httpx.Response(200, json={"updatedRange": body["range"]})
        return httpx.Response(404)

    monkeypatch.setattr(tools_reporting, "SHEETS_TRANSPORT", httpx.MockTransport(handler))
    _enable(ws, sheetId=SHEET_ID, weeklyDay=not_weekly_day(today_at(19, 10)))
    now = today_at(19, 10)
    run, actions = _run(ws, settings, now)
    by_kind = {a.kind: a for a in actions}
    sheet_action = by_kind["update_tracker_sheet"]
    assert sheet_action.status == "proposed" and sheet_action.requires_approval  # always needs approval, even at L2
    assert sheet_action.payload["row"][0] == f"daily:{now:%Y-%m-%d}"

    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow(), member_id="usr-mansi")
    assert get_tool("update_tracker_sheet").dry_run(ctx, sheet_action.payload)["mode"] == "append or update" and calls == []

    sheet_action.status = "approved"
    ws.flush()
    done = runner.execute_action(ws, settings, sheet_action.id, member_id="usr-mansi")
    assert done.status == "done", done.result
    assert done.result["mode"] == "appended" and done.result["headerWritten"]
    assert sheet["rows"][0][0] == "Key" and sheet["rows"][1][0] == f"daily:{now:%Y-%m-%d}"

    # The same key again updates the row in place; undo restores the previous values.
    changed = {**sheet_action.payload, "row": [f"daily:{now:%Y-%m-%d}", "daily", "x", "y", 99]}
    result = get_tool("update_tracker_sheet").run(ctx, changed)
    assert result["mode"] == "updated" and sheet["rows"][1][4] == 99
    get_tool("update_tracker_sheet").undo(ctx, changed, result["undo"])
    assert sheet["rows"][1] == done.payload["row"] or sheet["rows"][1][4] != 99
    # Undo of the append clears what was appended.
    get_tool("update_tracker_sheet").undo(ctx, done.payload, done.undo)
    assert sheet["rows"] == []


def test_sheet_not_configured(ws, settings):
    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow())
    with pytest.raises(ToolError, match="not_configured"):
        get_tool("update_tracker_sheet").run(ctx, {"spreadsheetId": SHEET_ID, "key": "daily:x", "row": ["daily:x"]})


def test_preview_endpoint_renders_without_sending(client, mails):
    res = client.get(api("/agents/reporter/preview?kind=weekly"))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["kind"] == "weekly" and "<table" in body["html"] and "LEADS" in body["text"] and body["subject"]
    assert {s["key"] for s in body["sections"]} >= {"leads", "qualified", "spend", "agentActions"}
    assert body["sheet"]["configured"] is False and mails == []
    assert client.get(api("/agents/reporter/preview?kind=monthly")).status_code == 422


def test_other_workspace_leads_are_not_counted(connection, ws, settings, mails, team):
    other = "ws-rep-other"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id=other, name="Other", plan="Starter", timezone="UTC", currency="INR", reporting_start=date(2026, 11, 1),
                        reporting_end=date(2026, 11, 30), reporting_label="Nov", baseline_start=date(2026, 10, 1),
                        baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
        s.flush()
        s.add(AdsLead(workspace_id=other, meta_lead_id="ml_other_1", ad_id="x", created_time=meta_time(today_at(12)), platform="facebook",
                      qualification_status="sbi_strong"))
        s.commit()
    _enable(ws)
    run, _actions = _run(ws, settings, today_at(19, 10))
    assert run.context_snapshot["reports"]["daily"]["leads"]["total"] == 0
