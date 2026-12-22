"""P2-2 / X-8: core notification service, inbox API, member preferences and the optional e-mail channel.

Synthetic data only; no e-mail leaves the process (senders are fakes) and Meta is never called.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.tenancy import CrossTenantWriteError, bind_workspace
from app.models import (
    InstagramConnection, InstagramPublication, InstagramSyncRun, Notification, NotificationDelivery, NotificationPreference, TeamMember,
    WorkspaceSettings,
)
from app.services import notification_events, notifications
from app.services.notifications import Event
from app.services.permissions import ROLE_PERMISSIONS

from .conftest import DEV_WORKSPACE, api, make_settings
from .test_isolation import OTHER, other_workspace  # noqa: F401  (second-tenant fixture)
from .test_live_data_isolation import make_live

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

OWNER, ADMIN, EDITOR = "usr-mansi", "usr-rahul", "usr-ananya"


def bound(connection, workspace_id: str = DEV_WORKSPACE) -> Session:
    s = Session(bind=connection, join_transaction_mode="create_savepoint")
    bind_workspace(s, workspace_id)
    return s


def event(key: str = "k1", **overrides) -> Event:
    values = {"event_type": "sync.failed", "key": key, "category": "account", "title": "Sync failed for @brand",
              "body": "The latest sync failed.", "severity": "high", "href": "/accounts"}
    values.update(overrides)
    return Event(**values)


def holders(connection, permission: str, workspace_id: str = DEV_WORKSPACE) -> set[str]:
    with Session(bind=connection) as s:
        rows = s.scalars(select(TeamMember).where(TeamMember.workspace_id == workspace_id, TeamMember.status == "active"))
        return {m.id for m in rows if permission in ROLE_PERMISSIONS[getattr(m.access, "value", m.access)]}


def mine(connection, member_id: str) -> list[Notification]:
    with Session(bind=connection) as s:
        return list(s.scalars(select(Notification).where(Notification.recipient_member_id == member_id)))


def email_settings(db_url: str, **overrides):
    values = {"notifications_email_enabled": True, "smtp_host": "smtp.invalid.test", "smtp_from": "NADIA <no-reply@invalid.test>"}
    values.update(overrides)
    return make_settings(db_url, **values)


# ---------------------------------------------------------------------------------------------- notify()
def test_each_event_creates_one_notification_per_eligible_member(connection):
    """AC-P2-2a: recipients are the active members holding the permission, one row each, nothing for anyone else."""
    expected = holders(connection, "accounts:manage")
    assert OWNER in expected and ADMIN in expected and EDITOR not in expected
    with bound(connection) as s:
        result = notifications.notify(s, event(), permission="accounts:manage")
        s.commit()
    assert result.error is None and len(result.created) == len(expected)
    with Session(bind=connection) as s:
        rows = s.scalars(select(Notification).where(Notification.event_key == "k1")).all()
    assert {r.recipient_member_id for r in rows} == expected
    row = rows[0]
    assert row.workspace_id == DEV_WORKSPACE and not row.is_demo and not row.read and row.read_at is None
    assert row.event_type == "sync.failed" and row.category == "account" and row.priority == "high" and row.created_at is not None


def test_preferences_are_respected_and_security_is_mandatory(connection):
    with bound(connection) as s:
        s.add(NotificationPreference(member_id=ADMIN, categories={"account": False, "security": False}, email_enabled=False))
        s.commit()
    with bound(connection) as s:
        result = notifications.notify(s, event("pref-1"), permission="accounts:manage")
        security = notifications.notify(s, event("pref-2", event_type="security.role_changed", category="security"),
                                        member_ids=[ADMIN])
        s.commit()
    assert result.skipped == {"member_category_off": 1}
    assert {n.event_key for n in mine(connection, ADMIN)} == {"pref-2"}  # security reaches them anyway
    assert security.created and OWNER in {n.recipient_member_id for n in mine(connection, OWNER)}

    with bound(connection) as s:  # the workspace switches a category off for everyone (Settings, settings:manage)
        row = s.get(WorkspaceSettings, DEV_WORKSPACE)
        row.notification_preferences = {**row.notification_preferences, "categories": {**row.notification_preferences["categories"], "leads": False}}
        s.commit()
    with bound(connection) as s:
        off = notifications.notify(s, event("pref-3", event_type="lead.received", category="leads"), permission="read")
        s.commit()
    assert not off.created and off.skipped.get("workspace_category_off")


def test_repeated_and_concurrent_events_never_duplicate(engine):
    """The same key from retries or from two workers at once writes one row per recipient (unique index + ON CONFLICT)."""
    key = f"concurrent-{datetime.now(timezone.utc).timestamp()}"
    barrier = threading.Barrier(2)
    results: list = []

    def produce():
        with Session(bind=engine) as s:
            bind_workspace(s, DEV_WORKSPACE)
            barrier.wait()
            results.append(notifications.notify(s, event(key), permission="accounts:manage"))
            s.commit()

    threads = [threading.Thread(target=produce) for _ in range(2)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        with Session(bind=engine) as s:
            bind_workspace(s, DEV_WORKSPACE)
            again = notifications.notify(s, event(key), permission="accounts:manage")
            s.commit()
            rows = s.scalars(select(Notification).where(Notification.event_key == key)).all()
            recipients = [r.recipient_member_id for r in rows]
        assert len(recipients) == len(set(recipients)) > 0
        assert sum(len(r.created) for r in results) == len(recipients)
        assert sum(r.duplicates for r in results) == len(recipients)  # the slower producer only found duplicates
        assert not again.created and again.duplicates == len(recipients)
    finally:
        with Session(bind=engine) as s:  # this test commits outside the per-test transaction: clean up its rows
            s.execute(delete(Notification).where(Notification.event_key == key))
            s.commit()


def test_notify_needs_a_bound_workspace(connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        with pytest.raises(CrossTenantWriteError):
            notifications.notify(s, event("unbound"), permission="read")


def test_invalid_events_are_programming_errors(connection):
    with bound(connection) as s:
        for bad in (event(category="nope"), event(severity="loud"), event(event_type="NoDots"), event(key="has spaces"), event(title=" ")):
            with pytest.raises(notifications.NotificationInputError):
                notifications.notify(s, bad, permission="read")


def test_a_failing_notification_never_breaks_the_business_operation(connection, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("database hiccup")

    with bound(connection) as s:
        member = s.get(TeamMember, EDITOR)
        member.last_active_label = "business change"
        monkeypatch.setattr(notifications, "recipients", boom)
        result = notifications.notify(s, event("boom"), permission="read")
        s.commit()
    assert result.error == "RuntimeError" and not result.created
    with Session(bind=connection) as s:
        assert s.get(TeamMember, EDITOR).last_active_label == "business change"


def test_a_rolled_back_business_transaction_takes_its_notification_with_it(connection):
    with bound(connection) as s:
        assert notifications.notify(s, event("rolled-back"), permission="read").created
        s.rollback()
    with Session(bind=connection) as s:
        assert s.scalar(select(func.count()).select_from(Notification).where(Notification.event_key == "rolled-back")) == 0


def test_secrets_are_masked_lengths_bounded_and_links_internal(connection):
    with bound(connection) as s:
        notifications.notify(s, event(
            "redact", title="Failed access_token=abc123secret", body="Bearer EAAB" + "x" * 40 + " and key=hunter2 " + "y" * 3000,
            href="https://evil.example/phish", meta=(("Header", "Authorization: Bearer abcdefghijklmnop"),) * 20,
        ), member_ids=[OWNER])
        notifications.notify(s, event("href-2", href="//evil.example"), member_ids=[OWNER])
        notifications.notify(s, event("href-3", href="/accounts/live/igc_1?tab=sync"), member_ids=[OWNER])
        s.commit()
    rows = {n.event_key: n for n in mine(connection, OWNER)}
    r = rows["redact"]
    text = r.title + r.body + str(r.meta)
    assert "abc123secret" not in text and "hunter2" not in text and "EAAB" not in text and "abcdefghijklmnop" not in text
    assert len(r.body) <= notifications.MAX_BODY and len(r.meta) == notifications.MAX_META
    assert r.href is None and r.primary_action["href"] == "/notifications"
    assert rows["href-2"].href is None and rows["href-3"].href == "/accounts/live/igc_1?tab=sync"
    for bad in ("javascript:alert(1)", "/\\evil", "http://x", "/ok\nSet-Cookie: x", "/a:b"):
        assert notifications.safe_href(bad) is None


# -------------------------------------------------------------------------------------------- inbox API
def make_personal(connection, member_id: str, count: int = 1, prefix: str = "p", category: str = "account") -> list[str]:
    ids = []
    base = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
    with bound(connection) as s:
        for i in range(count):
            ids += notifications.notify(s, event(f"{prefix}-{member_id}-{i}", category=category, title=f"{prefix} {i}"),
                                        member_ids=[member_id], now=base + timedelta(minutes=i)).created
        s.commit()
    return ids


def test_members_see_their_own_and_shared_notifications_never_anothers(client, client_as, connection):
    admin = client_as(ADMIN)
    owner_ids, admin_ids = make_personal(connection, OWNER, 2), make_personal(connection, ADMIN, 1)
    shared = {n["id"] for n in client.get(api("/notifications?pageSize=100")).json() if "scope" not in n}
    owner_view = {n["id"] for n in client.get(api("/notifications?pageSize=100")).json()}
    admin_view = {n["id"] for n in admin.get(api("/notifications?pageSize=100")).json()}
    assert set(owner_ids) <= owner_view and not set(admin_ids) & owner_view
    assert set(admin_ids) <= admin_view and not set(owner_ids) & admin_view
    assert shared <= admin_view  # legacy / seed rows stay shared by the workspace

    before_admin = admin.get(api("/notifications/unread-count")).json()
    assert client.get(api("/notifications/unread-count")).json() == before_admin + 2 - 1
    # Another member's notification does not exist for you: read, dismiss.
    assert client.patch(api(f"/notifications/{admin_ids[0]}"), json={"read": True}).status_code == 404
    assert client.delete(api(f"/notifications/{admin_ids[0]}")).status_code == 404
    assert mine(connection, ADMIN)[0].read is False


def test_mark_read_and_mark_all_read_touch_only_the_members_rows(client, client_as, connection):
    admin = client_as(ADMIN)
    owner_ids = make_personal(connection, OWNER, 2)
    make_personal(connection, ADMIN, 2)
    response = client.patch(api(f"/notifications/{owner_ids[0]}"), json={"read": True})
    assert response.status_code == 200 and response.json()["read"] is True
    with Session(bind=connection) as s:
        assert s.get(Notification, owner_ids[0]).read_at is not None
    assert client.post(api("/notifications/mark-all-read")).status_code == 200
    assert client.get(api("/notifications/unread-count")).json() == 0
    assert all(not n.read for n in mine(connection, ADMIN))  # untouched
    assert admin.get(api("/notifications/unread-count")).json() >= 2
    assert client.patch(api(f"/notifications/{owner_ids[1]}"), json={"read": False}).json()["read"] is False


def test_other_workspaces_never_count_or_leak(client, connection, other_workspace):  # noqa: F811
    before = client.get(api("/notifications/unread-count")).json()
    with bound(connection, OTHER) as s:
        notifications.notify(s, event("other-ws"), permission="read")
        s.commit()
    assert client.get(api("/notifications/unread-count")).json() == before
    ids = {n["id"] for n in client.get(api("/notifications?pageSize=100")).json()}
    assert "ntf-other" not in ids and not any(n.event_key == "other-ws" for n in mine(connection, OWNER))
    other_row = Session(bind=connection).scalar(select(Notification.id).where(Notification.event_key == "other-ws"))
    assert client.patch(api(f"/notifications/{other_row}"), json={"read": True}).status_code == 404
    assert client.patch(api("/notifications/ntf-other"), json={"read": True}).status_code == 404


def test_pagination_is_stable_and_filters_combine(client, connection, empty_client):
    ids = make_personal(connection, OWNER, 7)
    pages = [client.get(api(f"/notifications?page={p}&pageSize=3")).json() for p in (1, 2, 3, 4)]
    assert [len(p) for p in pages] == [3, 3, 1, 0]
    seen = [n["id"] for p in pages for n in p]
    assert seen == list(reversed(ids))  # newest first, no gaps, no repeats
    assert client.get(api("/notifications?pageSize=101")).status_code == 422
    make_personal(connection, OWNER, 2, prefix="lead", category="leads")
    leads = client.get(api("/notifications?category=leads")).json()
    assert len(leads) == 2 and {n["category"] for n in leads} == {"leads"}
    client.patch(api(f"/notifications/{ids[0]}"), json={"read": True})
    unread_account = client.get(api("/notifications?category=account&unread=true&pageSize=100")).json()
    assert ids[0] not in {n["id"] for n in unread_account} and len(unread_account) == 6
    first = pages[0][0]
    assert first["scope"] == "personal" and first["eventType"] == "sync.failed" and first["createdAt"] and first["timeLabel"].endswith("ago")


def test_viewers_dismiss_their_own_notifications_but_not_shared_ones(viewer_client, client, connection):
    own = make_personal(connection, "usr-viewer", 1)[0]
    shared = next(n["id"] for n in client.get(api("/notifications?pageSize=100")).json() if "scope" not in n)
    assert viewer_client.delete(api(f"/notifications/{shared}")).status_code == 403
    assert viewer_client.delete(api(f"/notifications/{own}")).status_code == 200
    assert viewer_client.post(api("/notifications/mark-all-read")).status_code == 200


def test_live_workspaces_show_no_seeded_notifications(client, connection):
    make_live(connection)
    assert client.get(api("/notifications")).json() == [] and client.get(api("/notifications/unread-count")).json() == 0
    ids = make_personal(connection, OWNER, 1)
    listed = client.get(api("/notifications")).json()
    assert [n["id"] for n in listed] == ids and client.get(api("/notifications/unread-count")).json() == 1


# -------------------------------------------------------------------------------------- my preferences
def test_member_preferences_default_save_and_validation(client, client_as, connection):
    body = client.get(api("/notifications/preferences/me")).json()
    assert all(body["categories"].values()) and set(body["categories"]) == set(notifications.CATEGORIES)
    assert body["mandatory"] == ["security"] and body["email"] == {"enabled": False, "available": False, "unavailableReason": "disabled"}
    saved = client.put(api("/notifications/preferences/me"), json={"categories": {"campaigns": False}, "emailEnabled": True}).json()
    assert saved["categories"]["campaigns"] is False and saved["categories"]["leads"] is True and saved["email"]["enabled"] is True
    assert saved["email"]["available"] is False  # opting in never claims that e-mail can be sent
    refused = client.put(api("/notifications/preferences/me"), json={"categories": {"security": False}})
    assert refused.status_code == 422
    assert client.put(api("/notifications/preferences/me"), json={"categories": {"unknown": False}}).status_code == 422
    admin = client_as(ADMIN).get(api("/notifications/preferences/me")).json()
    assert admin["categories"]["campaigns"] is True and admin["email"]["enabled"] is False  # one member's choice is theirs only
    with Session(bind=connection) as s:
        assert s.get(NotificationPreference, OWNER).workspace_id == DEV_WORKSPACE


def test_viewers_may_set_their_own_preferences_but_not_the_workspaces(viewer_client):
    assert viewer_client.put(api("/notifications/preferences/me"), json={"categories": {"ai": False}}).status_code == 200
    workspace = viewer_client.get(api("/notifications/preferences")).json()
    assert viewer_client.put(api("/notifications/preferences"), json=workspace).status_code == 403


# --------------------------------------------------------------------------------------------- e-mail
def opt_in(connection, member_id: str = OWNER, *, live: bool = True) -> None:
    """The member switches e-mail on. E-mail exists only for live workspaces, so the workspace is made live too."""
    if live:
        make_live(connection)
    with bound(connection) as s:
        s.merge(NotificationPreference(member_id=member_id, workspace_id=DEV_WORKSPACE, categories={}, email_enabled=True))
        s.commit()


def test_email_is_off_by_default_and_queued_only_for_opted_in_members_when_smtp_is_configured(connection, db_url):
    """AC-P2-2b."""
    opt_in(connection)
    with bound(connection) as s:
        off = notifications.notify(s, event("mail-off"), settings=make_settings(db_url), permission="accounts:manage")
        no_smtp = notifications.notify(s, event("mail-nosmtp"), settings=make_settings(db_url, notifications_email_enabled=True),
                                       permission="accounts:manage")
        on = notifications.notify(s, event("mail-on"), settings=email_settings(db_url), permission="accounts:manage")
        s.commit()
    assert off.emails_queued == 0 and no_smtp.emails_queued == 0
    # In a live workspace the seeded (demo) members are not real people: the real Owner is the one recipient, opted in.
    assert on.emails_queued == 1 and len(on.created) == 1
    with Session(bind=connection) as s:
        rows = s.scalars(select(NotificationDelivery)).all()
    assert len(rows) == 1 and rows[0].status == "pending" and rows[0].channel == "email"


def deliveries(connection) -> list[NotificationDelivery]:
    with Session(bind=connection) as s:
        return list(s.scalars(select(NotificationDelivery)))


def test_email_delivery_records_the_real_outcome_and_retries(connection, db_url):
    settings = email_settings(db_url, notifications_email_max_attempts=2)
    opt_in(connection)
    with bound(connection) as s:
        notifications.notify(s, event("mail-retry"), settings=settings, member_ids=[OWNER])
        s.commit()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    sent: list[dict] = []

    def failing(_settings, **kwargs):
        raise ConnectionRefusedError("smtp down")

    now = datetime.now(timezone.utc)
    assert notifications.deliver_due_emails(factory, settings, sender=failing, now=now) == {"pending": 1}
    row = deliveries(connection)[0]
    assert row.status == "pending" and row.attempts == 1 and row.last_error == "ConnectionRefusedError" and row.sent_at is None
    assert notifications.deliver_due_emails(factory, settings, sender=failing, now=now) == {}  # backoff: not due yet
    later = now + timedelta(minutes=5)
    assert notifications.deliver_due_emails(factory, settings, sender=failing, now=later) == {"failed": 1}
    assert deliveries(connection)[0].status == "failed" and deliveries(connection)[0].sent_at is None

    with bound(connection) as s:
        notifications.notify(s, event("mail-ok"), settings=settings, member_ids=[OWNER])
        s.commit()

    def ok(_settings, **kwargs):
        sent.append(kwargs)
        return True

    assert notifications.deliver_due_emails(factory, settings, sender=ok, now=later) == {"sent": 1}
    assert len(sent) == 1 and sent[0]["to"] and "/accounts" in sent[0]["text"] and sent[0]["raise_errors"] is True
    assert notifications.deliver_due_emails(factory, settings, sender=ok, now=later + timedelta(hours=1)) == {}  # never twice
    assert {d.status for d in deliveries(connection)} == {"failed", "sent"}


def test_queued_email_is_closed_not_sent_when_email_is_switched_off_or_the_member_opts_out(connection, db_url):
    settings = email_settings(db_url)
    opt_in(connection)
    with bound(connection) as s:
        notifications.notify(s, event("mail-a"), settings=settings, member_ids=[OWNER])
        s.commit()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    called: list = []
    assert notifications.deliver_due_emails(factory, make_settings(db_url), sender=lambda *a, **k: called.append(1)) == {"failed": 1}
    assert called == [] and deliveries(connection)[0].last_error == "disabled"
    with bound(connection) as s:
        notifications.notify(s, event("mail-b"), settings=settings, member_ids=[OWNER])
        s.execute(update(NotificationPreference).where(NotificationPreference.member_id == OWNER).values(email_enabled=False))
        s.commit()
    assert notifications.deliver_due_emails(factory, settings, sender=lambda *a, **k: called.append(1)) == {"failed": 1}
    assert called == [] and {d.last_error for d in deliveries(connection)} == {"disabled", "opted_out"}


# ------------------------------------------------------------------------------------ real producers
def no_agents(connection) -> None:
    """X-8: the agents (ops_watchdog included) are switched off; core notifications must not need them."""
    from app.models import Agent

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(Agent).values(enabled=False))
        s.commit()


def ig_connection(connection, status: str = "connected") -> str:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(InstagramConnection(id="igc_ntf0001", workspace_id=DEV_WORKSPACE, ig_user_id="17840000000009999", username="brand_live",
                                  status=status, granted_scopes=["instagram_business_basic"], connected_at=datetime(2026, 12, 1, tzinfo=timezone.utc)))
        s.commit()
    return "igc_ntf0001"


def test_worker_sync_failures_notify_admins_without_any_agent(connection):
    from app.services.instagram import jobs

    no_agents(connection)
    cid = ig_connection(connection)
    managers = holders(connection, "accounts:manage")
    for category in ("bad_request", "token_invalid"):
        with bound(connection) as s:  # the worker binds the job's workspace before it processes the job
            job = InstagramSyncRun(id=f"igr_ntf_{category}", workspace_id=DEV_WORKSPACE, connection_id=cid, trigger="scheduled",
                                   status="running", warnings=[], api_version="v26.0", max_retries=0)
            s.add(job)
            s.flush()
            jobs._fail(job, s.get(InstagramConnection, cid), category, "failed")
            s.commit()
    with Session(bind=connection) as s:
        rows = s.scalars(select(Notification).where(Notification.entity_id == cid)).all()
    by_type = {}
    for r in rows:
        by_type.setdefault(r.event_type, set()).add(r.recipient_member_id)
    assert by_type == {"sync.failed": managers, "connection.reauth_required": managers}
    assert all("token" not in r.body.lower() or "authorization" in r.body.lower() for r in rows)
    # The same failure again the same day does not notify twice.
    with bound(connection) as s:
        job = InstagramSyncRun(id="igr_ntf_again", workspace_id=DEV_WORKSPACE, connection_id=cid, trigger="scheduled", status="running",
                               warnings=[], api_version="v26.0", max_retries=0)
        s.add(job)
        s.flush()
        conn = s.get(InstagramConnection, cid)
        conn.status = "connected"
        jobs._fail(job, conn, "bad_request", "failed")
        s.commit()
    with Session(bind=connection) as s:
        assert s.scalar(select(func.count()).select_from(Notification).where(Notification.entity_id == cid,
                                                                              Notification.event_type == "sync.failed")) == len(managers)


def test_publishing_results_reach_the_author(connection):
    from app.services.instagram import publishing

    cid = ig_connection(connection)
    with bound(connection) as s:
        pub = InstagramPublication(id="igp_ntf0001", workspace_id=DEV_WORKSPACE, connection_id=cid, kind="image", status="publishing",
                                   items=[], options={}, containers={}, attempts=1, created_by_member_id=EDITOR)
        s.add(pub)
        s.flush()
        publishing._finish(s, pub, s.get(InstagramConnection, cid), "failed", code="media_rejected", message="rejected")
        s.commit()
    rows = mine(connection, EDITOR)
    assert [r.event_type for r in rows] == ["publishing.failed"] and rows[0].category == "content" and rows[0].priority == "high"
    assert not mine(connection, OWNER) or all(r.event_type != "publishing.failed" for r in mine(connection, OWNER))


def test_role_changes_and_password_changes_notify_only_that_member(client, connection):
    assert client.patch(api(f"/workspace/members/{EDITOR}"), json={"access": "Viewer"}).status_code == 200
    rows = mine(connection, EDITOR)
    assert [(r.event_type, r.category) for r in rows] == [("security.role_changed", "security")]
    assert "Editor" in rows[0].body and "Viewer" in rows[0].body
    assert not any(r.event_type == "security.role_changed" for r in mine(connection, OWNER))
    with bound(connection) as s:
        notification_events.password_changed(s, member_id=OWNER)
        s.commit()
    assert [r.event_type for r in mine(connection, OWNER)] == ["security.password_changed"]


# =============================================================================== Unit 3 review: NTF-1
def agent_ctx(s: Session, settings, *, now: datetime | None = None, limits: dict | None = None, action_id: str | None = None):
    from app.agents.base import AgentContext

    return AgentContext(db=s, settings=settings, workspace_id=DEV_WORKSPACE, now=now or datetime.now(timezone.utc), limits=limits or {},
                        action_id=action_id)


def alert(**overrides) -> dict:
    payload = {"title": "Instagram @brand needs to be reconnected", "body": "Instagram rejected NADIA's access. Reconnect the account.",
               "severity": "urgent", "category": "account", "href": "/settings?tab=instagram", "fixLabel": "Reconnect",
               "agentTitle": "Ops watchdog"}
    payload.update(overrides)
    return payload


def test_agent_alerts_follow_the_category_audience_and_member_preferences_not_the_payload(connection, db_url):
    """An agent (or AI text in its payload) cannot pick recipients: the category decides, and preferences apply."""
    from app.agents.tools import get_tool

    with bound(connection) as s:
        s.merge(NotificationPreference(member_id=ADMIN, workspace_id=DEV_WORKSPACE, categories={"account": False}, email_enabled=False))
        s.commit()
    with bound(connection) as s:
        result = get_tool("notify").run(agent_ctx(s, make_settings(db_url)), alert(
            recipients=["someone@evil.test"], memberIds=[EDITOR], permission="read", href="https://evil.test/x", eventKey="lead:spoofed",
            body="Token EAAB" + "x" * 40 + " was rejected"))
        s.commit()
    rows = [s for s in (mine(connection, m) for m in (OWNER, ADMIN, EDITOR))]
    assert len(rows[0]) == 1 and rows[1] == [] and rows[2] == []  # Owner yes; Admin switched account off; Editor not in the audience
    note = rows[0][0]
    assert note.event_type == "agent.alert" and note.event_key.startswith("agent:") and note.recipient_member_id == OWNER
    assert note.href is None or note.href.startswith("/") and "evil" not in (note.href or "")
    assert "EAAB" not in note.body and note.badge["label"] == "Ops watchdog"
    assert result["skipped"] == {"member_category_off": 1} and result["emailSkipped"] == "disabled" and "emailed" not in result


def test_agent_alert_email_needs_the_switch_live_workspace_opt_in_and_respects_quiet_hours(connection, db_url):
    from app.agents.tools import get_tool

    noon = datetime(2026, 12, 14, 6, 30, tzinfo=timezone.utc)  # 12:00 IST
    with bound(connection) as s:  # demo workspace: never e-mail, even with everything switched on
        demo = get_tool("notify").run(agent_ctx(s, email_settings(db_url), now=noon), alert())
        s.commit()
    assert demo["emailsQueued"] == 0
    opt_in(connection)  # live workspace, Owner opted in
    with bound(connection) as s:
        quiet = get_tool("notify").run(agent_ctx(s, email_settings(db_url), now=noon, limits={"quiet_hours": {"start": "11:00", "end": "13:00"}}),
                                       alert(title="Quiet"))
        on = get_tool("notify").run(agent_ctx(s, email_settings(db_url), now=noon), alert(title="Loud"))
        s.commit()
    assert quiet["emailsQueued"] == 0 and quiet["emailSkipped"] == "quiet_hours" and quiet["recipients"] == 1
    assert on["emailsQueued"] == 1 and on["emailSkipped"] is None
    assert [d.notification_id for d in deliveries(connection)] == on["notificationIds"]  # queued, not claimed as sent


def test_an_agent_and_a_core_producer_reporting_the_same_problem_notify_each_member_once(connection, db_url):
    from app.agents.ops_watchdog import OpsWatchdog
    from app.agents.tools import get_tool

    now = datetime.now(timezone.utc)
    snapshot = {"observedAt": now.isoformat(), "instagram": [{"id": "igc_dup0001", "username": "brand", "status": "needs_reauth",
                                                              "tokenExpiresAt": None, "lastErrorCode": "token_invalid", "missingScopes": []}]}
    proposals = [p for p in OpsWatchdog().plan(None, snapshot) if p.fingerprint == "ig_needs_reauth:igc_dup0001"]
    assert proposals and proposals[0].payload["eventKey"] == notification_events.reauth_key("instagram", "igc_dup0001", now)
    with bound(connection) as s:
        core = notification_events.reauth_required(s, platform="instagram", connection_id="igc_dup0001", name="@brand", now=now)
        agent = get_tool("notify").run(agent_ctx(s, make_settings(db_url), now=now), proposals[0].payload)
        s.commit()
    assert core.created and agent["notificationIds"] == [] and agent["alreadyNotified"] == len(core.created)
    with Session(bind=connection) as s:
        per_member = s.execute(select(Notification.recipient_member_id, func.count()).where(
            Notification.event_key == proposals[0].payload["eventKey"]).group_by(Notification.recipient_member_id)).all()
    assert per_member and all(n == 1 for _member, n in per_member)


def test_agent_undo_removes_every_row_the_action_wrote_and_a_retried_action_never_duplicates(connection, db_url):
    from app.agents.tools import get_tool

    tool = get_tool("notify")
    with bound(connection) as s:
        first = tool.run(agent_ctx(s, make_settings(db_url), action_id="aga_retry01"), alert())
        again = tool.run(agent_ctx(s, make_settings(db_url), action_id="aga_retry01"), alert())  # the same action, retried
        s.commit()
    assert len(first["notificationIds"]) == len(holders(connection, "accounts:manage")) and again["notificationIds"] == []
    with bound(connection) as s:
        undone = tool.undo(agent_ctx(s, make_settings(db_url)), alert(), first["undo"])
        s.commit()
    assert undone["removed"] == len(first["notificationIds"])
    with Session(bind=connection) as s:
        assert s.scalar(select(func.count()).select_from(Notification).where(Notification.id.in_(first["notificationIds"]))) == 0


def test_lead_tasks_reach_only_the_assignee(connection, db_url):
    from app.agents.tools_leads import _notify

    with bound(connection) as s:
        assignee = s.get(TeamMember, EDITOR)
        ids, queued, skipped = _notify(agent_ctx(s, make_settings(db_url)), title="Call task: Ask for PIN", body="Call and ask for the PIN code",
                                       href="/leads", assignee=assignee, label="Open lead")
        s.commit()
    assert len(ids) == 1 and queued == 0 and skipped == "disabled"
    assert [n.id for n in mine(connection, EDITOR)] == ids and not any(n.event_type == "agent.lead_task" for n in mine(connection, OWNER))


def test_report_email_goes_only_to_opted_in_members_while_email_is_on(connection, db_url, monkeypatch):
    from app.agents.tools import ToolError, get_tool

    sent: list[str] = []
    monkeypatch.setattr("app.services.mailer.send_email", lambda _s, *, to, **_k: sent.append(to) or True)
    with Session(bind=connection) as s:
        owner_email = s.get(TeamMember, OWNER).email
    domain = owner_email.split("@")[1]
    payload = {"subject": "NADIA daily report", "text": "Leads: 3", "recipients": [owner_email, f"stranger@{domain}"]}
    tool = get_tool("send_email_report")
    with bound(connection) as s:
        with pytest.raises(ToolError, match="switched off"):
            tool.run(agent_ctx(s, make_settings(db_url, smtp_host="smtp.invalid.test", smtp_from="n@invalid.test", allowed_email_domains=[domain])),
                     payload)
    settings = email_settings(db_url, allowed_email_domains=[domain])
    with bound(connection) as s, pytest.raises(ToolError, match="No recipient"):
        tool.run(agent_ctx(s, settings), payload)  # demo workspace / nobody opted in
    opt_in(connection)
    with bound(connection) as s:
        result = tool.run(agent_ctx(s, settings), payload)
    assert sent == [owner_email.lower()] and result["notOptedIn"] == [f"stranger@{domain}"]


# ======================================================================= Unit 3 review: e-mail delivery
def queue(connection, settings, key: str, member_id: str = OWNER) -> str:
    with bound(connection) as s:
        result = notifications.notify(s, event(key), settings=settings, member_ids=[member_id])
        s.commit()
    assert result.emails_queued == 1, result
    return result.created[0]


def test_demo_workspaces_never_queue_or_send_email(connection, db_url):
    from app.models import Workspace

    settings = email_settings(db_url)
    opt_in(connection, live=False)
    with bound(connection) as s:
        assert notifications.notify(s, event("demo-mail"), settings=settings, member_ids=[OWNER]).emails_queued == 0
        s.commit()
    make_live(connection)
    queue(connection, settings, "demo-later")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:  # the workspace turns back into a demo
        s.execute(update(Workspace).where(Workspace.id == DEV_WORKSPACE).values(is_demo=True))
        s.commit()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    called: list = []
    assert notifications.deliver_due_emails(factory, settings, sender=lambda *a, **k: called.append(1)) == {"failed": 1}
    assert called == [] and deliveries(connection)[0].last_error == "demo_workspace"


def test_delivery_rechecks_the_member_address_and_category_right_before_sending(connection, db_url):
    settings = email_settings(db_url)
    opt_in(connection)
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    sent: list[str] = []

    def sender(_s, *, to, **_k):
        sent.append(to)
        return True

    def change(**values):
        with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
            s.execute(update(TeamMember).where(TeamMember.id == OWNER).values(**values))
            s.commit()

    queue(connection, settings, "addr")
    change(email="owner.new@invalid.test")  # the address changed after the e-mail was queued
    assert notifications.deliver_due_emails(factory, settings, sender=sender) == {"sent": 1} and sent == ["owner.new@invalid.test"]

    queue(connection, settings, "cat")
    with bound(connection) as s:
        s.execute(update(NotificationPreference).where(NotificationPreference.member_id == OWNER).values(categories={"account": False}))
        s.commit()
    assert notifications.deliver_due_emails(factory, settings, sender=sender) == {"failed": 1}
    with bound(connection) as s:
        s.execute(update(NotificationPreference).where(NotificationPreference.member_id == OWNER).values(categories={}))
        s.commit()

    queue(connection, settings, "gone")
    change(status="suspended")  # deactivated after queuing
    assert notifications.deliver_due_emails(factory, settings, sender=sender) == {"failed": 1}
    assert sent == ["owner.new@invalid.test"]
    assert sorted(d.last_error or "" for d in deliveries(connection)) == ["", "category_off", "recipient_unavailable"]


def test_removed_members_get_nothing_queued_for_them(connection, db_url):
    settings = email_settings(db_url)
    make_live(connection)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(TeamMember(id="usr-ntf-temp", workspace_id=DEV_WORKSPACE, name="Temp", email="temp@invalid.test", role="Analyst", access="Admin",
                         status="active", last_active_label="now", is_demo=False))
        s.commit()
    opt_in(connection, "usr-ntf-temp")
    queue(connection, settings, "temp", "usr-ntf-temp")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(delete(TeamMember).where(TeamMember.id == "usr-ntf-temp"))
        s.commit()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    called: list = []
    assert deliveries(connection) == [] and mine(connection, "usr-ntf-temp") == []  # cascaded away with the membership
    assert notifications.deliver_due_emails(factory, settings, sender=lambda *a, **k: called.append(1)) == {} and called == []


def test_expired_claims_are_taken_over_but_never_beyond_the_attempt_limit(connection, db_url):
    settings = email_settings(db_url, notifications_email_max_attempts=3)
    opt_in(connection)
    stale = datetime.now(timezone.utc) - timedelta(minutes=10)
    worn, fresh = queue(connection, settings, "worn"), queue(connection, settings, "fresh")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:  # two workers died mid-send
        s.execute(update(NotificationDelivery).where(NotificationDelivery.notification_id == worn).values(status="sending", attempts=3,
                                                                                                          claimed_until=stale))
        s.execute(update(NotificationDelivery).where(NotificationDelivery.notification_id == fresh).values(status="sending", attempts=1,
                                                                                                           claimed_until=stale))
        s.commit()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    sent: list = []
    assert notifications.deliver_due_emails(factory, settings, sender=lambda *a, **k: sent.append(1) or True) == {"sent": 1}
    by_id = {d.notification_id: d for d in deliveries(connection)}
    assert len(sent) == 1 and by_id[fresh].status == "sent" and by_id[fresh].attempts == 2
    assert by_id[worn].status == "failed" and by_id[worn].last_error == "abandoned" and by_id[worn].sent_at is None


def test_two_workers_never_claim_the_same_delivery(engine):
    key = f"claim-{datetime.now(timezone.utc).timestamp()}"
    with Session(bind=engine) as s:
        bind_workspace(s, DEV_WORKSPACE)
        nid = notifications.notify(s, event(key), member_ids=[OWNER]).created[0]
        s.add(NotificationDelivery(id="ntd_claim_test", workspace_id=DEV_WORKSPACE, notification_id=nid, channel="email", status="pending",
                                   attempts=0))
        s.commit()
    now = datetime.now(timezone.utc)
    try:
        with Session(bind=engine) as holder:  # worker A holds the row (mid-claim)
            holder.execute(select(NotificationDelivery).where(NotificationDelivery.id == "ntd_claim_test").with_for_update())
            with Session(bind=engine) as other:
                assert notifications.claim_due(other, now=now, limit=10) == []  # worker B skips the locked row
            holder.rollback()
        with Session(bind=engine) as a, Session(bind=engine) as b:
            assert notifications.claim_due(a, now=now, limit=10) == ["ntd_claim_test"]
            assert notifications.claim_due(b, now=now, limit=10) == []  # already claimed (sending, claim not expired)
    finally:
        with Session(bind=engine) as s:  # this test commits outside the per-test transaction: clean up its rows
            s.execute(delete(Notification).where(Notification.event_key == key))
            s.commit()


def test_smtp_failures_log_the_error_class_only(connection, db_url, caplog):
    settings = email_settings(db_url, notifications_email_max_attempts=1)
    opt_in(connection)
    queue(connection, settings, "logs")
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)

    def leaky(_s, *, to, **_k):
        raise PermissionError(f"535 authentication failed for {to} password=hunter2-secret")

    with caplog.at_level("INFO"):
        assert notifications.deliver_due_emails(factory, settings, sender=leaky) == {"failed": 1}
    with Session(bind=connection) as s:
        address = s.get(TeamMember, OWNER).email
    assert "PermissionError" in caplog.text and "hunter2" not in caplog.text and address not in caplog.text
    assert deliveries(connection)[0].last_error == "PermissionError"


# =============================================================== Unit 3 review: rollback keeps privacy
def test_rollback_never_turns_personal_notifications_into_shared_ones_and_reupgrade_restores_them(engine, db_url):
    from alembic import command
    from sqlalchemy import inspect, text

    from .conftest import alembic_config

    stamp = datetime.now(timezone.utc)
    private = {OWNER: "PRIVATE owner salary review", ADMIN: "PRIVATE admin password changed"}
    with Session(bind=engine) as s:
        bind_workspace(s, DEV_WORKSPACE)
        ids = {m: notifications.notify(s, event(f"rb-{m}", title=t, category="security"), member_ids=[m], now=stamp).created[0]
               for m, t in private.items()}
        s.merge(NotificationPreference(member_id=EDITOR, workspace_id=DEV_WORKSPACE, categories={"ai": False}, email_enabled=True))
        s.add(NotificationDelivery(id="ntd_rb_test", workspace_id=DEV_WORKSPACE, notification_id=ids[OWNER], channel="email", status="pending",
                                   attempts=0))
        s.commit()
        shared_before = sorted(s.scalars(select(Notification.id).where(Notification.recipient_member_id.is_(None))))
    cfg = alembic_config(db_url)
    try:
        command.downgrade(cfg, "e7a1c3b5d9f2")
        with engine.connect() as c:
            titles = {r[0] for r in c.execute(text("SELECT title FROM notifications"))}
            assert not titles & set(private.values())  # nothing private became readable by the workspace
            assert sorted(r[0] for r in c.execute(text("SELECT id FROM notifications"))) == shared_before  # shared rows all kept
            held = {r[0]: r[1] for r in c.execute(text("SELECT recipient_member_id, title FROM notification_rollback_personal"))}
            assert held == private  # held aside, not destroyed
            assert c.execute(text("SELECT email_enabled FROM notification_rollback_preferences WHERE member_id = :m"), {"m": EDITOR}).scalar()
            assert c.execute(text("SELECT status FROM notification_rollback_deliveries WHERE id = 'ntd_rb_test'")).scalar() == "pending"
        command.upgrade(cfg, "head")
        assert not {t for t in inspect(engine).get_table_names() if t.startswith("notification_rollback_")}
        with Session(bind=engine) as s:
            restored = {n.recipient_member_id: n for n in s.scalars(select(Notification).where(Notification.id.in_(ids.values())))}
            assert {m: n.title for m, n in restored.items()} == private and restored[OWNER].category == "security"
            assert restored[OWNER].event_key == f"rb-{OWNER}" and restored[OWNER].created_at == stamp
            assert s.get(NotificationPreference, EDITOR).email_enabled is True
            delivery = s.get(NotificationDelivery, "ntd_rb_test")
            assert delivery.status == "failed" and delivery.last_error == "rolled_back"  # never sent late
    finally:
        with Session(bind=engine) as s:
            s.execute(delete(Notification).where(Notification.event_key.in_([f"rb-{m}" for m in private])))
            s.execute(delete(NotificationPreference).where(NotificationPreference.member_id == EDITOR))
            s.commit()
