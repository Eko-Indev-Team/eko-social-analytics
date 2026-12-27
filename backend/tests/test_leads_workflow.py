"""Unit 9: lead integrity and the ad-lead workflow (P1-18, P1-17, X-3). Real PostgreSQL; synthetic data only; no network.

* P1-18  server-side ``origin`` filter on ``GET /leads/unified`` (before counts and paging), ``educationOk`` / ESAF answer.
* P1-17  ad-lead follow-up status, notes and assignee (``PATCH /ads/leads/{id}``): RBAC, workspace isolation, CSRF, strict
         bodies, optimistic versioning, a real row-lock race, audit without PII; attribution and its backfill; syncs keep
         human-managed fields.
* X-3    ``adLeads`` on ``GET /dashboard/summary``: same definition as the lead list, null when unavailable.
* Privacy: anonymising an ad lead clears its notes and keeps workflow / attribution (Unit 8 registry).
* Migration: downgrade keeps entered workflow values in a holding table and re-upgrade restores them.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import ActivityEvent, AdsLead, AdsMetaAd, Lead, TeamMember
from app.services.ads import attribution, queries
from app.services.auth import AuthContext
from app.services.privacy import retention

from .conftest import DEV_WORKSPACE, alembic_config, api, make_settings, migrate_and_seed
from .test_ads_core_sync import run_sync
from .test_isolation import other_workspace  # noqa: F401 — imported fixture
from .test_privacy import OWNER, policy
from .test_unified_platform import platform_meta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

ADS = {"61001": "62001", "61002": "62002"}  # Meta ad id → Meta campaign id
EDITOR, ADMIN = "usr-ananya", "usr-rahul"
N_AD = 23


def session(connection) -> Session:
    s = Session(bind=connection, join_transaction_mode="create_savepoint")
    bind_workspace(s, DEV_WORKSPACE)
    return s


@pytest.fixture
def dataset(connection):
    """23 listed ad leads over two stored ads (five with the same created time), one unlisted ad lead (no ad), and twelve
    extra Instagram leads over every source, on top of the ten seeded Instagram leads."""
    with session(connection) as s:
        for ad_id, campaign_id in ADS.items():
            s.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id=ad_id, campaign_id=campaign_id, campaign_name=f"Camp {campaign_id}",
                            ad_name=f"Ad {ad_id}", last_seen_at=datetime.now(UTC)))
        platforms = ("facebook", "instagram", None)
        statuses = ("sbi_strong", "esaf_pitch", "needs_info", "not_qualified")
        education = (True, False, None)
        for i in range(N_AD):
            at = datetime(2026, 11, 10, 10, tzinfo=UTC) + timedelta(hours=0 if i < 5 else i)  # the first five share a time
            created = at.strftime("%Y-%m-%dT%H:%M:%S+0000")
            s.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id=f"{70000 + i}", ad_id=list(ADS)[i % 2], form_id="F1",
                          created_time=created, name=f"Ad Person {i}", phone=f"+9190000{i:05d}", platform=platforms[i % 3],
                          qualification_status=statuses[i % 4], education_ok=education[i % 3], answers={}))
        s.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id="79999", ad_id=None, created_time="2026-11-01T00:00:00+0000", answers={}))
        campaign = s.scalar(text("SELECT id FROM campaigns WHERE workspace_id = :w ORDER BY id LIMIT 1"), {"w": DEV_WORKSPACE})
        sources = ("comment", "dm", "bio_link", "profile_visit")
        for i in range(12):
            s.add(Lead(id=f"lead-u9-{i}", workspace_id=DEV_WORKSPACE, campaign_id=campaign, name=f"Insta Person {i}", handle=f"u9_handle_{i}",
                       location="Testpur", score=40, status="new", source=sources[i % 4], last_contact_label="x", first_message="hi",
                       education_ok=education[i % 3]))
        s.commit()


def all_items(client, query: str = "") -> list[dict]:
    body = client.get(api(f"/leads/unified?pageSize=200{query}")).json()
    assert body["total"] == len(body["items"]) <= 200
    return body["items"]


def expected_origin_ids(connection, origin: str) -> set[str]:
    """Straight from the database, independently of the endpoint."""
    with session(connection) as s:
        if origin == "ad_form":
            ads = set(s.scalars(select(AdsMetaAd.ad_id)))
            return {f"ad:{lead.meta_lead_id}" for lead in s.scalars(select(AdsLead)) if lead.ad_id in ads}
        sources = {"comment": {"comment"}, "dm": {"dm"}, "website": {"bio_link"}, "other": {"profile_visit"}}[origin]
        return {f"ig:{lead.id}" for lead in s.scalars(select(Lead)) if getattr(lead.source, "value", lead.source) in sources}


# ============================================================================== P1-18 origin filter
@pytest.mark.parametrize("origin", ["ad_form", "comment", "dm", "website", "other"])
def test_origin_filter_runs_on_the_server_before_counts_and_paging(client, connection, dataset, origin):
    """AC-P1-18a: total, per-platform counts and every page describe the filtered rows of the whole workspace."""
    expected = expected_origin_ids(connection, origin)
    assert expected  # every origin has rows in the dataset
    first = client.get(api(f"/leads/unified?origin={origin}&pageSize=4")).json()
    assert first["total"] == len(expected) and first["counts"]["all"] == len(expected)
    seen: list[str] = []
    pages = -(-len(expected) // 4)
    for page in range(1, pages + 1):
        body = client.get(api(f"/leads/unified?origin={origin}&pageSize=4&page={page}")).json()
        assert body["total"] == len(expected) and 0 < len(body["items"]) <= 4
        assert all(i["origin"] == origin for i in body["items"])
        seen += [i["id"] for i in body["items"]]
    assert len(seen) == len(set(seen)) and set(seen) == expected  # nothing lost or repeated across pages
    beyond = client.get(api(f"/leads/unified?origin={origin}&pageSize=4&page={pages + 1}")).json()
    assert beyond["items"] == [] and beyond["total"] == len(expected)
    items = all_items(client, f"&origin={origin}")
    # The platform tabs count by attribution.countedUnder (main, 24 Dec 2026, services/lead_attribution.py): a Meta
    # lead-form lead whose platform Meta did not report counts under Facebook, so a tab is not always the item's platform.
    if origin == "ad_form":
        assert any(i["platform"] is None for i in items)  # the dataset has such leads
        assert all(i["attribution"]["countedUnder"] == (i["platform"] or "facebook") for i in items)
    assert first["counts"]["facebook"] == sum(1 for i in items if i["attribution"]["countedUnder"] == "facebook")
    assert first["counts"]["instagram"] == sum(1 for i in items if i["attribution"]["countedUnder"] == "instagram")


def test_origin_paging_is_deterministic_when_times_are_equal(client, dataset):
    walk = lambda: [i["id"] for p in range(1, 7) for i in client.get(api(f"/leads/unified?origin=ad_form&pageSize=4&page={p}")).json()["items"]]  # noqa: E731
    first, second = walk(), walk()
    assert first == second and len(first) == N_AD
    full = all_items(client, "&origin=ad_form")
    assert [i["id"] for i in full] == first
    keys = [(i["createdAt"], i["id"]) for i in full]
    assert keys == sorted(keys, reverse=True)  # newest first, then id: ties are ordered, not random
    ties = [i["id"] for i in full if i["createdAt"].startswith("2026-11-10T10:00:00")]
    assert len(ties) == 5 and ties == sorted(ties, reverse=True)


def test_origin_combines_with_platform_search_status_and_qualification(client, dataset):
    everything = all_items(client)
    combos = [
        ("&origin=ad_form&platform=instagram", lambda i: i["origin"] == "ad_form" and i["platform"] == "instagram"),
        ("&origin=ad_form&qualification=sbi_strong", lambda i: i["origin"] == "ad_form" and i["qualificationStatus"] == "sbi_strong"),
        ("&origin=comment&status=new", lambda i: i["origin"] == "comment" and i["status"] == "new"),
        ("&origin=ad_form&q=Ad 61002", lambda i: i["origin"] == "ad_form" and i["adName"] == "Ad 61002"),
        ("&origin=dm&qualification=unchecked", lambda i: i["origin"] == "dm" and not i["qualificationStatus"]),
    ]
    for query, keep in combos:
        want = {i["id"] for i in everything if keep(i)}
        body = client.get(api(f"/leads/unified?pageSize=200{query}")).json()
        assert {i["id"] for i in body["items"]} == want and body["total"] == len(want), query
    platform_tab = client.get(api("/leads/unified?origin=ad_form&platform=facebook&pageSize=3")).json()
    assert platform_tab["total"] == sum(1 for i in everything if i["origin"] == "ad_form" and i["attribution"]["countedUnder"] == "facebook")
    assert platform_tab["counts"]["all"] == sum(1 for i in everything if i["origin"] == "ad_form")  # tab counts: before the tab
    empty = client.get(api("/leads/unified?origin=ad_form&q=no-such-lead-anywhere")).json()
    assert empty == {**empty, "items": [], "total": 0, "counts": {"all": 0, "facebook": 0, "instagram": 0, "kiosk": 0}}


@pytest.mark.parametrize("bad", ["Ad_Form", "email", "", "ad_form,dm"])
def test_unknown_origin_values_are_rejected(client, bad):
    assert client.get(api(f"/leads/unified?origin={bad}")).status_code == 422


def test_origin_is_workspace_scoped(client_as, other_workspace, dataset):  # noqa: F811
    bob = client_as("mem-bob", workspace_id=other_workspace, user_id="usr_bob")
    assert bob.get(api("/leads/unified?origin=ad_form")).json()["total"] == 0
    assert [i["id"] for i in bob.get(api("/leads/unified?origin=comment")).json()["items"]] == ["ig:lead-other"]


# ============================================================================== P1-18 ESAF / education
def test_education_and_esaf_answers_keep_unknown_apart_from_no(client, connection, dataset):
    """AC-P1-18b: true / false / null (not known) are returned as stored, never a guessed false."""
    items = {i["id"]: i for i in all_items(client)}
    with session(connection) as s:
        for lead in s.scalars(select(AdsLead).where(AdsLead.ad_id.is_not(None))):
            item = items[f"ad:{lead.meta_lead_id}"]
            assert item["educationOk"] is lead.education_ok and item["esafResponse"] is None
        for lead in s.scalars(select(Lead).where(Lead.id.like("lead-u9-%"))):
            assert items[f"ig:{lead.id}"]["educationOk"] is lead.education_ok
    assert {i["educationOk"] for i in items.values()} >= {True, False, None}


def test_saved_esaf_answer_survives_workflow_edits_and_a_resync(client, connection, db_url):
    """Regression for the Unit 7 fix: the staff ESAF answer is persisted, returned by both lists, kept by unrelated
    edits and by the next Meta sync."""
    with session(connection) as s:
        run_sync(s, db_url, platform_meta())
        s.commit()
    assert client.patch(api("/ads/leads/9004"), json={"esafResponse": "no"}).status_code == 200
    assert client.patch(api("/ads/leads/9004"), json={"status": "contacted", "notes": "Called once"}).status_code == 200
    with session(connection) as s:
        run_sync(s, db_url, platform_meta())
        s.commit()
    unified = next(i for i in all_items(client) if i["id"] == "ad:9004")
    listed = next(i for i in client.get(api("/ads/leads")).json() if i["id"] == "9004")
    assert unified["esafResponse"] == listed["esafResponse"] == "no" and listed["esafResponseSource"] == "staff"
    assert unified["status"] == listed["status"] == "contacted" and listed["notes"] == "Called once"


# ============================================================================== P1-17 workflow
def ad_lead(client, lead_id: str = "70003") -> dict:
    return next(i for i in client.get(api("/ads/leads")).json() if i["id"] == lead_id)


def test_editor_changes_status_notes_and_assignee_and_they_persist(client_as, client, connection, dataset):
    editor = client_as(EDITOR)
    before = ad_lead(client)
    assert (before["status"], before["notes"], before["assigneeMemberId"], before["workflowVersion"]) == ("new", None, None, 0)
    r = editor.patch(api("/ads/leads/70003"), json={"status": "contacted", "notes": "  Wants a call after 6pm  ",
                                                     "assigneeMemberId": ADMIN, "expectedVersion": 0})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["status"], body["notes"], body["assigneeMemberId"], body["workflowVersion"]) == ("contacted", "Wants a call after 6pm", ADMIN, 1)
    assert body["assigneeName"] and body["assigneeActive"] is True and body["statusChangedAt"]
    # A fresh read (another client = a new session, as after logout / login) shows the stored values.
    again = ad_lead(client)
    assert (again["status"], again["notes"], again["assigneeMemberId"], again["workflowVersion"]) == ("contacted", "Wants a call after 6pm", ADMIN, 1)
    unified = next(i for i in all_items(client) if i["id"] == "ad:70003")
    assert unified["status"] == "contacted" and unified["assigneeMemberId"] == ADMIN and unified["assigneeName"] == body["assigneeName"]
    assert "notes" not in unified  # the list never carries note text
    # Clearing: blank notes and a null assignee.
    cleared = editor.patch(api("/ads/leads/70003"), json={"notes": "   ", "assigneeMemberId": None}).json()
    assert cleared["notes"] is None and cleared["assigneeMemberId"] is None and cleared["workflowVersion"] == 2
    # Nothing changed → no new version and no audit row.
    events = connection.execute(text("SELECT count(*) FROM activity_events WHERE payload->>'lead_id' = '70003'")).scalar()
    same = editor.patch(api("/ads/leads/70003"), json={"status": "contacted"}).json()
    assert same["workflowVersion"] == 2
    assert connection.execute(text("SELECT count(*) FROM activity_events WHERE payload->>'lead_id' = '70003'")).scalar() == events


def test_status_filter_includes_ad_leads_with_their_workflow_status(client, dataset):
    assert client.patch(api("/ads/leads/70004"), json={"status": "lost"}).status_code == 200
    lost = all_items(client, "&status=lost")
    assert "ad:70004" in {i["id"] for i in lost} and all(i["status"] == "lost" for i in lost)


def test_changes_are_audited_without_note_text_or_lead_pii(client, connection, dataset):
    client.patch(api("/ads/leads/70005"), json={"status": "qualified", "notes": "Aadhaar 1234 5678 9012, husband Ramesh",
                                                "assigneeMemberId": EDITOR})
    with session(connection) as s:
        event = s.scalar(select(ActivityEvent).where(ActivityEvent.payload["lead_id"].astext == "70005")
                         .order_by(ActivityEvent.created_at.desc()))
        assert event.payload["type"] == "AD_LEAD_UPDATED" and set(event.payload["fields"]) == {"status", "notes", "assignee"}
        dump = f"{event.summary} {event.narrative} {event.payload} {event.diff}"
        assert "Aadhaar" not in dump and "Ramesh" not in dump and "Ad Person" not in dump and "+9190000" not in dump
        assert {d["field"] for d in event.diff} == {"Status", "Notes", "Assigned to"}
        assert next(d for d in event.diff if d["field"] == "Notes")["after"] == "added"


def test_viewer_cannot_change_ad_leads_and_never_sees_notes(client, viewer_client, dataset):
    client.patch(api("/ads/leads/70006"), json={"notes": "private remark"})
    for body in ({"status": "lost"}, {"notes": "x"}, {"assigneeMemberId": EDITOR}, {"esafResponse": "yes"}):
        r = viewer_client.patch(api("/ads/leads/70006"), json=body)
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    seen = next(i for i in viewer_client.get(api("/ads/leads")).json() if i["id"] == "70006")
    assert seen["notes"] is None and seen["name"] is None and seen["status"] == "new"
    assert ad_lead(client, "70006")["notes"] == "private remark"


def test_another_workspace_cannot_read_or_change_our_leads(client_as, client, other_workspace, dataset):  # noqa: F811
    bob = client_as("mem-bob", workspace_id=other_workspace, user_id="usr_bob")  # Owner of the other workspace
    r = bob.patch(api("/ads/leads/70007"), json={"status": "lost"})
    assert r.status_code == 404
    assert ad_lead(client, "70007")["status"] == "new"
    # …and our members cannot be handed another workspace's member, nor assign our lead to bob.
    r = client.patch(api("/ads/leads/70007"), json={"assigneeMemberId": "mem-bob"})
    assert r.status_code == 422 and r.json()["error"]["message"] == "That person is not a member of this workspace."
    unknown = client.patch(api("/ads/leads/70007"), json={"assigneeMemberId": "mem-nobody"})
    assert unknown.status_code == 422 and unknown.json()["error"]["message"] == r.json()["error"]["message"]  # no probing


def test_only_active_members_who_can_see_leads_can_be_assigned(client, viewer_client, connection, dataset):
    r = client.patch(api("/ads/leads/70008"), json={"assigneeMemberId": "usr-viewer"})
    assert r.status_code == 422 and "Viewer" in r.json()["error"]["message"]
    with session(connection) as s:
        s.get(TeamMember, EDITOR).status = "suspended"
        s.commit()
    r = client.patch(api("/ads/leads/70008"), json={"assigneeMemberId": EDITOR})
    assert r.status_code == 422 and "not an active member" in r.json()["error"]["message"]


def test_an_assignment_survives_suspension_and_is_flagged_then_cleared_when_the_member_row_goes(client, connection, dataset):
    assert client.patch(api("/ads/leads/70009"), json={"assigneeMemberId": EDITOR}).status_code == 200
    with session(connection) as s:
        s.get(TeamMember, EDITOR).status = "suspended"
        s.commit()
    flagged = ad_lead(client, "70009")
    assert flagged["assigneeMemberId"] == EDITOR and flagged["assigneeActive"] is False
    # A member row that is deleted (member removal is a separate workflow; FK SET NULL) leaves the lead unassigned.
    with session(connection) as s:
        s.add(TeamMember(id="usr-u9-temp", workspace_id=DEV_WORKSPACE, name="Temp Caller", email="temp.caller@eko.example", role="Caller",
                         access="Editor", status="active", last_active_label="now"))
        s.commit()
    assert client.patch(api("/ads/leads/70010"), json={"assigneeMemberId": "usr-u9-temp"}).json()["assigneeName"] == "Temp Caller"
    with session(connection) as s:
        s.execute(text("DELETE FROM team_members WHERE id = 'usr-u9-temp'"))
        s.commit()
    gone = ad_lead(client, "70010")
    assert gone["assigneeMemberId"] is None and gone["assigneeName"] is None and gone["status"] == "new"


def test_sample_members_cannot_be_assigned_in_a_live_workspace(client, connection, live_dev_workspace, dataset):
    with session(connection) as s:
        sample = s.execute(text("SELECT id FROM team_members WHERE workspace_id = :w AND is_demo AND status = 'active' "
                                "AND access IN ('Editor', 'Admin') LIMIT 1"), {"w": DEV_WORKSPACE}).scalar()
    assert sample is not None
    r = client.patch(api("/ads/leads/70011"), json={"assigneeMemberId": sample})
    assert r.status_code == 422
    assert client.patch(api("/ads/leads/70011"), json={"assigneeMemberId": EDITOR}).status_code == 200  # a real (live) member


@pytest.mark.parametrize("body", [{}, {"expectedVersion": 0}, {"status": None}, {"status": "won"}, {"notes": "x" * 4001},
                                  {"assigneeMemberId": ""}, {"leadName": "x"}, {"status": "new", "workspaceId": "ws-other"},
                                  {"expectedVersion": -1, "status": "new"}])
def test_strict_bodies(client, dataset, body):
    assert client.patch(api("/ads/leads/70012"), json=body).status_code == 422


def test_unknown_and_unlisted_leads_are_404(client, dataset):
    assert client.patch(api("/ads/leads/123456"), json={"status": "lost"}).status_code == 404
    assert client.patch(api("/ads/leads/79999"), json={"status": "lost"}).status_code == 404  # no ad: not listed anywhere


def test_csrf_is_required_for_changes(client, dataset):
    token = client.headers.pop("X-CSRF-Token")
    try:
        assert client.patch(api("/ads/leads/70013"), json={"status": "lost"}).status_code == 403
    finally:
        client.headers["X-CSRF-Token"] = token
    assert ad_lead(client, "70013")["status"] == "new"


def test_a_stale_version_is_refused_with_409(client, client_as, dataset):
    assert client.patch(api("/ads/leads/70014"), json={"status": "contacted", "expectedVersion": 0}).status_code == 200
    stale = client_as(EDITOR).patch(api("/ads/leads/70014"), json={"status": "lost", "expectedVersion": 0})
    assert stale.status_code == 409 and stale.json()["error"]["details"]["currentVersion"] == 1
    assert ad_lead(client, "70014")["status"] == "contacted"


def test_an_esaf_answer_is_audited_but_does_not_change_the_follow_up_version(client, connection, dataset):
    """An ESAF click in the drawer must not turn the follow-up form that is open next to it into a stale (409) save."""
    with session(connection) as s:
        s.execute(text("UPDATE ads_leads SET qualification_status = 'esaf_pitch', education_ok = true WHERE meta_lead_id = '70015'"))
        s.commit()
    r = client.patch(api("/ads/leads/70015"), json={"esafResponse": "yes"})
    assert r.status_code == 200 and r.json()["esafResponse"] == "yes" and r.json()["workflowVersion"] == 0
    assert client.patch(api("/ads/leads/70015"), json={"status": "contacted", "expectedVersion": 0}).json()["workflowVersion"] == 1
    # occurred_at is the application clock at each audit write. created_at (server now()) is the same for both rows here,
    # because the test runs inside one outer transaction, and the ids are random: ordering by them was nondeterministic.
    fields = connection.execute(text("SELECT payload->'fields' FROM activity_events WHERE payload->>'lead_id' = '70015' "
                                     "ORDER BY occurred_at")).scalars().all()
    assert fields == [["esaf_response"], ["status"]]


# ------------------------------------------------------------------------- real concurrency (committed rows)
@pytest.fixture
def committed_lead(engine):
    """One committed ad lead + ad (other tests' transactions never see it); removed afterwards."""
    with Session(engine) as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="68001", campaign_id="69001", last_seen_at=datetime.now(UTC)))
        s.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id="68500", ad_id="68001", answers={}))
        s.commit()
    yield "68500"
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM activity_events WHERE payload->>'lead_id' IN ('68500', '68600')"))
        conn.execute(text("DELETE FROM ads_leads WHERE workspace_id = :w AND meta_lead_id IN ('68500', '68600')"), {"w": DEV_WORKSPACE})
        conn.execute(text("DELETE FROM ads_meta_ads WHERE workspace_id = :w AND ad_id = '68001'"), {"w": DEV_WORKSPACE})


def _ctx(member: str = OWNER) -> AuthContext:
    return AuthContext(user_id=f"usr_test_{member}", member_id=member, workspace_id=DEV_WORKSPACE, role="Owner", session_id="s",
                       session_token_digest="d")


def test_two_concurrent_edits_with_the_same_version_cannot_both_win(engine, db_url, committed_lead):
    """The second writer waits on the row lock, then sees the new version and gets 409 instead of overwriting."""
    from app.core.errors import ConflictError
    from app.services.common import AUTH_KEY

    settings = make_settings(db_url)
    holder, waiter = Session(engine), Session(engine)
    outcome: dict[str, object] = {}
    try:
        for s in (holder, waiter):
            bind_workspace(s, DEV_WORKSPACE)
            s.info[AUTH_KEY] = _ctx()
        lead = holder.scalar(select(AdsLead).where(AdsLead.meta_lead_id == committed_lead).with_for_update())

        def second():
            try:
                queries.update_lead(waiter, settings, _ctx(), committed_lead, status="lost", expected_version=0)
                waiter.commit()
                outcome["result"] = "updated"
            except ConflictError:
                waiter.rollback()
                outcome["result"] = "conflict"

        thread = threading.Thread(target=second)
        thread.start()
        time.sleep(0.5)
        assert thread.is_alive()  # blocked on the lock
        lead.status, lead.workflow_version = "contacted", lead.workflow_version + 1
        holder.commit()
        thread.join(10)
        assert outcome["result"] == "conflict"
    finally:
        holder.close()
        waiter.close()
    with Session(engine) as s:
        bind_workspace(s, DEV_WORKSPACE)
        row = s.scalar(select(AdsLead).where(AdsLead.meta_lead_id == committed_lead))
        assert (row.status, row.workflow_version) == ("contacted", 1)


def test_concurrent_deliveries_of_one_lead_store_one_row(engine, committed_lead):
    """The webhook's insert … ON CONFLICT DO NOTHING on (workspace, Meta lead id): two sessions at once → one row."""
    from sqlalchemy.dialects.postgresql import insert

    first, second = Session(engine), Session(engine)
    created: list[bool] = []
    try:
        for s in (first, second):
            bind_workspace(s, DEV_WORKSPACE)
        stmt = insert(AdsLead).values(workspace_id=DEV_WORKSPACE, meta_lead_id="68600", answers={}).on_conflict_do_nothing(
            index_elements=["workspace_id", "meta_lead_id"]).returning(AdsLead.id)
        created.append(first.execute(stmt).scalar() is not None)
        thread = threading.Thread(target=lambda: created.append(second.execute(stmt).scalar() is not None))
        thread.start()
        time.sleep(0.3)
        first.commit()
        thread.join(10)
        second.commit()
    finally:
        first.close()
        second.close()
    assert sorted(created) == [False, True]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM ads_leads WHERE meta_lead_id = '68600'")).scalar() == 1


# ============================================================================== P1-17 sync keeps human fields
def test_a_meta_sync_never_overwrites_status_notes_assignee_or_version(client, connection, db_url):
    with session(connection) as s:
        run_sync(s, db_url, platform_meta())
        s.commit()
    edited = client.patch(api("/ads/leads/9002"), json={"status": "converted", "notes": "Joined", "assigneeMemberId": EDITOR,
                                                       "esafResponse": "yes"}).json()
    for _ in range(2):  # the same pull again, then once more
        with session(connection) as s:
            run_sync(s, db_url, platform_meta())
            s.commit()
    after = ad_lead(client, "9002")
    for key in ("status", "notes", "assigneeMemberId", "workflowVersion", "esafResponse", "esafResponseSource", "statusChangedAt"):
        assert after[key] == edited[key], key
    with session(connection) as s:
        assert s.scalar(select(func.count()).select_from(AdsLead).where(AdsLead.meta_lead_id == "9002")) == 1


# ============================================================================== P1-17 attribution
def test_sync_attributes_leads_to_the_campaign_of_their_stored_ad_and_never_invents_an_ad_set(client, connection, db_url):
    with session(connection) as s:
        run_sync(s, db_url, platform_meta())
        s.commit()
        ads = {a.ad_id: a.campaign_id for a in s.scalars(select(AdsMetaAd))}
        for lead in s.scalars(select(AdsLead).where(AdsLead.ad_id.is_not(None))):
            assert lead.meta_adset_id is None  # the legacy pull does not ask Meta for it, so it is not known
            if attribution.meta_id(ads.get(lead.ad_id)):
                assert (lead.meta_campaign_id, lead.campaign_attribution) == (ads[lead.ad_id], "ad")
            else:
                assert lead.meta_campaign_id is None and lead.campaign_attribution is None
    item = next(i for i in all_items(client) if i["kind"] == "ad")
    assert item["metaAdsetId"] is None and "campaignAttribution" in item


def test_attribution_rules():
    row = AdsLead(meta_lead_id="1")
    attribution.apply(row, ad_campaign_id="555")
    assert (row.meta_campaign_id, row.campaign_attribution, row.meta_adset_id) == ("555", "ad", None)
    attribution.apply(row, lead_campaign_id="777", lead_adset_id="888")  # Meta's lead object wins
    assert (row.meta_campaign_id, row.campaign_attribution, row.meta_adset_id) == ("777", "lead", "888")
    attribution.apply(row, ad_campaign_id="999")  # an ad-derived value never replaces Meta's own
    attribution.apply(row, lead_campaign_id="", lead_adset_id=None)  # missing values never blank stored ones
    attribution.apply(row, lead_campaign_id="0", lead_adset_id="12a")  # nor do malformed ones
    assert (row.meta_campaign_id, row.campaign_attribution, row.meta_adset_id) == ("777", "lead", "888")
    assert [attribution.meta_id(v) for v in ("120", " 120 ", "0", "000", "", None, True, "1e3", "x" * 3, "9" * 65)] == \
        ["120", "120", None, None, None, None, None, None, None, None]


def test_backfill_is_idempotent_workspace_bound_and_skips_unknown_ads(connection, other_workspace, dataset):  # noqa: F811
    with session(connection) as s:
        s.execute(text("UPDATE ads_leads SET meta_campaign_id = NULL, campaign_attribution = NULL WHERE workspace_id = :w"),
                  {"w": DEV_WORKSPACE})
        # Another workspace holds an ad with the same Meta ad id but a different campaign: it must not leak across.
        s.execute(text("INSERT INTO ads_meta_ads (workspace_id, ad_id, campaign_id, last_seen_at) VALUES (:w, '61001', '66666', now())"),
                  {"w": other_workspace})
        first = attribution.backfill(s)
        rows = {lead.meta_lead_id: (lead.meta_campaign_id, lead.campaign_attribution) for lead in s.scalars(select(AdsLead))}
        assert first == N_AD and attribution.backfill(s) == 0  # run twice → same rows
        assert {r for k, r in rows.items() if k != "79999"} == {("62001", "ad"), ("62002", "ad")}
        assert rows["79999"] == (None, None)  # a lead without an ad gets nothing
        assert {lead.meta_lead_id: (lead.meta_campaign_id, lead.campaign_attribution) for lead in s.scalars(select(AdsLead))} == rows


def test_attribution_is_shown_with_its_source_and_unavailable_stays_null(client, connection, dataset):
    with session(connection) as s:
        attribution.backfill(s)
        lead = s.scalar(select(AdsLead).where(AdsLead.meta_lead_id == "70001"))
        attribution.apply(lead, lead_campaign_id="62002", lead_adset_id="63002")
        s.commit()
    items = {i["id"]: i for i in all_items(client)}
    assert (items["ad:70001"]["metaCampaignId"], items["ad:70001"]["metaAdsetId"], items["ad:70001"]["campaignAttribution"]) == \
        ("62002", "63002", "lead")
    assert (items["ad:70000"]["metaCampaignId"], items["ad:70000"]["metaAdsetId"], items["ad:70000"]["campaignAttribution"]) == \
        ("62001", None, "ad")
    ig = next(i for i in items.values() if i["kind"] == "instagram")
    assert (ig["metaCampaignId"], ig["metaAdsetId"], ig["campaignAttribution"], ig["assignable"]) == (None, None, None, False)


# ============================================================================== X-3 adLeads KPI
def test_ad_leads_kpi_counts_the_listed_ad_leads_per_platform(client, dataset):
    body = client.get(api("/dashboard/summary")).json()
    ad_items = [i for i in all_items(client) if i["kind"] == "ad"]
    assert body["sources"]["facebookAds"] is True
    assert body["kpis"]["adLeads"] == len(ad_items) == N_AD
    assert client.get(api("/leads/unified?origin=ad_form")).json()["total"] == body["kpis"]["adLeads"]  # same definition
    for platform in ("facebook", "instagram"):
        want = sum(1 for i in ad_items if i["platform"] == platform)
        assert body["byPlatform"][platform]["adLeads"] == want
        assert client.get(api(f"/dashboard/summary?platform={platform}")).json()["kpis"]["adLeads"] == want
    assert body["kpis"]["adLeads"] > body["byPlatform"]["facebook"]["adLeads"] + body["byPlatform"]["instagram"]["adLeads"]  # unknown platform
    assert any("not a count reported by Meta" in n for n in body["notes"])


def test_ad_leads_kpi_is_zero_with_ads_but_no_leads_and_null_without_ads(client, empty_client, connection):
    empty = empty_client.get(api("/dashboard/summary")).json()
    assert empty["sources"]["facebookAds"] is False and empty["kpis"]["adLeads"] is None  # unavailable, not 0
    assert all(empty["byPlatform"][p]["adLeads"] is None for p in ("facebook", "instagram"))
    with session(connection) as s:
        s.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="64001", campaign_id="65001", last_seen_at=datetime.now(UTC)))
        s.commit()
    body = empty_client.get(api("/dashboard/summary")).json()
    assert body["sources"]["facebookAds"] is True and body["kpis"]["adLeads"] == 0  # a real zero


def test_live_workspace_shows_only_its_real_leads_and_counts(client, connection, live_dev_workspace, dataset):
    """AC-U9-L: in a live workspace the sample Instagram leads are not listed and nothing sample is counted."""
    items = all_items(client)
    with session(connection) as s:
        samples = set(s.scalars(text("SELECT id FROM leads WHERE workspace_id = :w AND is_demo"), {"w": DEV_WORKSPACE}))
    assert samples and not ({f"ig:{i}" for i in samples} & {i["id"] for i in items})
    assert client.get(api("/dashboard/summary")).status_code == 409  # Unit 11: legacy sample summary refused when live
    leads = client.get(api("/dashboard/metrics?days=90")).json()["leads"]
    listed = [i for i in items if i["kind"] == "ad"]
    assert leads["adLeadSubmissions"]["value"] == len(listed) == N_AD  # the lead list's definition; the unassigned lead is not counted
    assert leads["adLeadPeople"]["value"] == N_AD  # every dataset lead has its own number
    assert leads["adLeadsFacebook"]["value"] == sum(1 for i in listed if i["platform"] == "facebook")
    assert leads["adLeadsInstagram"]["value"] == sum(1 for i in listed if i["platform"] == "instagram")
    # The dataset's twelve real Instagram leads are stored now (today), after the period (complete days ending yesterday);
    # the ten sample leads are never counted in a live workspace.
    assert leads["instagramConversations"]["value"] == 0


# ============================================================================== privacy (Unit 8 registry)
def test_anonymising_an_ad_lead_clears_notes_and_keeps_workflow_and_attribution(client, connection, live_dev_workspace, db_url):
    settings = make_settings(db_url).model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        s.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id="61001", campaign_id="62001", last_seen_at=datetime.now(UTC)))
        s.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id="70500", ad_id="61001", name="Old Person", phone="+919800000500",
                      answers={"q": "a"}, notes="Spoke to her brother", status="lost", assignee_member_id=EDITOR, workflow_version=3,
                      meta_campaign_id="62001", meta_adset_id="63001", campaign_attribution="lead",
                      created_at=datetime.now(UTC) - timedelta(days=90)))
        policy(s, DEV_WORKSPACE, "lead_pii", "anonymise", 30)
        s.flush()
        assert retention.execute(s, settings, "lead_pii", member_id=OWNER, trigger="manual").status == "purged"
        lead = s.scalar(select(AdsLead).where(AdsLead.meta_lead_id == "70500"))
        assert (lead.name, lead.phone, lead.answers, lead.notes) == (None, None, {}, None)
        assert (lead.status, lead.assignee_member_id, lead.workflow_version) == ("lost", EDITOR, 3)
        assert (lead.meta_campaign_id, lead.meta_adset_id, lead.campaign_attribution) == ("62001", "63001", "lead")
        s.rollback()


def test_a_legal_hold_stops_the_anonymisation_of_notes(connection, live_dev_workspace, db_url):
    from .test_privacy import hold

    settings = make_settings(db_url).model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        s.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id="70501", notes="kept under hold", answers={},
                      created_at=datetime.now(UTC) - timedelta(days=90)))
        policy(s, DEV_WORKSPACE, "lead_pii", "anonymise", 30)
        hold(s, DEV_WORKSPACE, "lead_pii")
        result = retention.execute(s, settings, "lead_pii", member_id=OWNER, trigger="manual")
        assert result.status != "purged"
        assert s.scalar(select(AdsLead.notes).where(AdsLead.meta_lead_id == "70501")) == "kept under hold"
        s.rollback()


# ============================================================================== migration
def test_migration_downgrade_holds_entered_workflow_values_and_upgrade_restores_them(engine, db_url):
    cfg = alembic_config(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO ads_meta_ads (workspace_id, ad_id, campaign_id, last_seen_at) VALUES (:w, '61001', '62001', now())"),
                         {"w": DEV_WORKSPACE})
            conn.execute(text("INSERT INTO ads_leads (workspace_id, meta_lead_id, ad_id, answers) VALUES "
                              "(:w, '71001', '61001', '{}'), (:w, '71002', '61001', '{}'), (:w, '71003', NULL, '{}')"), {"w": DEV_WORKSPACE})
            conn.execute(text("UPDATE ads_leads SET status = 'converted', notes = 'Signed up', assignee_member_id = 'usr-ananya', "
                              "workflow_version = 4, status_changed_at = now(), meta_campaign_id = '62009', meta_adset_id = '63009', "
                              "campaign_attribution = 'lead' WHERE meta_lead_id = '71001'"))
        command.downgrade(cfg, "d7a4f2c9e1b3")
        cols = {c["name"] for c in inspect(engine).get_columns("ads_leads")}
        assert not cols & {"status", "notes", "assignee_member_id", "meta_campaign_id", "meta_adset_id", "workflow_version"}
        with engine.connect() as conn:
            held = conn.execute(text("SELECT lead_id, status, notes FROM _held_ads_lead_workflow")).all()
        assert [(h.status, h.notes) for h in held] == [("converted", "Signed up")]  # only the lead with entered values
        fks = {fk["referred_table"] for fk in inspect(engine).get_foreign_keys("_held_ads_lead_workflow")}
        assert fks == {"ads_leads", "team_members"}
        command.upgrade(cfg, "head")
        assert not inspect(engine).has_table("_held_ads_lead_workflow")
        with engine.connect() as conn:
            rows = {r.meta_lead_id: r for r in conn.execute(text(
                "SELECT meta_lead_id, status, notes, assignee_member_id, workflow_version, meta_campaign_id, meta_adset_id, "
                "campaign_attribution FROM ads_leads WHERE meta_lead_id LIKE '7100%'"))}
        assert (rows["71001"].status, rows["71001"].notes, rows["71001"].assignee_member_id, rows["71001"].workflow_version) == \
            ("converted", "Signed up", "usr-ananya", 4)
        assert (rows["71001"].meta_campaign_id, rows["71001"].meta_adset_id, rows["71001"].campaign_attribution) == ("62009", "63009", "lead")
        assert (rows["71002"].status, rows["71002"].meta_campaign_id, rows["71002"].campaign_attribution) == ("new", "62001", "ad")  # backfill
        assert (rows["71003"].meta_campaign_id, rows["71003"].campaign_attribution) == (None, None)

        # Nothing entered → a plain downgrade without a holding table.
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM ads_leads WHERE meta_lead_id = '71001'"))
        command.downgrade(cfg, "d7a4f2c9e1b3")
        assert not inspect(engine).has_table("_held_ads_lead_workflow")
        command.upgrade(cfg, "head")
    finally:
        migrate_and_seed(engine, db_url)
