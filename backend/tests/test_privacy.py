"""Unit 8 — privacy policies, legal holds, retention previews and purges, and the signed data-deletion lifecycle
(P0-5, P0-6; docs/PRIVACY.md). Synthetic rows in the test transaction (rolled back) unless a test needs real concurrency,
in which case it commits into its own workspace and removes it afterwards. No provider is ever called (network guard)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.tenancy import bind_workspace
from app.models import (
    ActivityEvent, AdsLead, Campaign, CommentClassification, AdsOperation, AdsWebsiteSignup, CredentialRevocation, DataRetentionPolicy,
    DirectMessage, FacebookComment,
    FacebookPage, FacebookPost, InstagramComment, InstagramConnection, InstagramDataDeletionRequest, InstagramMedia,
    InstagramToken, Lead, LeadAISummary, LegalHold, MetaWebhookEvent, Notification, Workspace,
)
from app.services.privacy import classes, deletion, policies, reapply, retention

from .conftest import DEV_WORKSPACE, api, make_settings, make_workspace_live


FB_SECRET, IG_SECRET = "u8-facebook-secret-000001", "u8-instagram-secret-00001"
OWNER, ADMIN, EDITOR = "usr-mansi", "usr-rahul", "usr-ananya"
OTHER = "ws-u8-other"
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def signed(payload: dict, secret: str, algorithm: str = "HMAC-SHA256") -> str:
    body = base64.urlsafe_b64encode(json.dumps({"algorithm": algorithm, **payload}).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    return f"{sig}.{body}"


@pytest.fixture
def settings(db_url):
    from pydantic import SecretStr

    # Only the two apps' ids and secrets matter to the signed callbacks (no provider is ever called).
    return make_settings(db_url).model_copy(update={"facebook_app_id": "u8fbapp", "facebook_app_secret": SecretStr(FB_SECRET),
                                                    "instagram_app_id": "u8igapp", "instagram_app_secret": SecretStr(IG_SECRET)})


@pytest.fixture
def live(connection):
    make_workspace_live(connection)


def session(connection) -> Session:
    return Session(bind=connection, join_transaction_mode="create_savepoint")


def add_workspace(s: Session, workspace_id: str = OTHER, *, demo: bool = False) -> None:
    s.add(Workspace(id=workspace_id, name="Unit 8 other", plan="Starter", timezone="UTC", currency="INR", is_demo=demo,
                    reporting_start=date(2026, 12, 1), reporting_end=date(2026, 12, 31), reporting_label="Dec",
                    baseline_start=date(2026, 11, 1), baseline_end=date(2026, 11, 30), baseline_label="Nov", last_synced_label="never"))
    s.flush()


def fb_page(s: Session, workspace_id: str, pid: str, user: str | None, *, connected_at: datetime | None = None) -> FacebookPage:
    page = FacebookPage(id=pid, page_id=f"pg-{pid}", name=f"Page {pid}", status="connected", connected_at=connected_at or NOW - timedelta(days=30),
                        workspace_id=workspace_id, provider_user_id=user, token_ciphertext="cipher", token_key_version=1)
    s.add(page)
    s.flush()
    s.add(FacebookPost(id=f"post-{pid}", page_id=pid, fb_post_id=f"fbp-{pid}", status="published", workspace_id=workspace_id))
    s.flush()
    s.add(FacebookComment(id=f"fbc-{pid}", page_id=pid, post_id=f"post-{pid}", fb_comment_id=f"c-{pid}", workspace_id=workspace_id,
                          author_name="Commenter Name", message="comment text", created_time=NOW - timedelta(days=40)))
    s.flush()
    return page


def ig_connection(s: Session, workspace_id: str, cid: str, user: str, *, connected_at: datetime | None = None) -> InstagramConnection:
    conn = InstagramConnection(id=cid, ig_user_id=f"igacct-{cid}", username=f"handle_{cid}", status="connected", granted_scopes=[],
                               connected_at=connected_at or NOW - timedelta(days=30), workspace_id=workspace_id, provider_user_id=user,
                               name="Person Name")
    s.add(conn)
    s.flush()
    s.add(InstagramToken(connection_id=cid, ciphertext="cipher", key_version=1, issued_at=NOW, workspace_id=workspace_id))
    s.add(InstagramMedia(id=f"m-{cid}", connection_id=cid, ig_media_id=f"igm-{cid}", first_seen_at=NOW, last_seen_at=NOW, workspace_id=workspace_id))
    s.flush()
    s.add(InstagramComment(id=f"igc-{cid}", connection_id=cid, media_id=f"m-{cid}", ig_comment_id=f"igcm-{cid}", text="hello",
                           username="someone", first_seen_at=NOW, last_seen_at=NOW, commented_at=NOW - timedelta(days=40),
                           workspace_id=workspace_id))
    s.add(MetaWebhookEvent(id=f"wh-{cid}", source="instagram", object="instagram", field="comments", dedup_key=f"d-{cid}",
                           account_id=f"igacct-{cid}", payload={"text": "hello"}, workspace_id=workspace_id))
    s.flush()
    return conn


def policy(s: Session, workspace_id: str, data_class: str, action: str, days: int | None = None) -> None:
    s.add(DataRetentionPolicy(id=f"pol-{workspace_id}-{data_class}", workspace_id=workspace_id, data_class=data_class,
                              action=action, retain_days=days))
    s.flush()


def hold(s: Session, workspace_id: str, data_class: str | None = None, hold_id: str = "hold-u8") -> None:
    s.add(LegalHold(id=hold_id, workspace_id=workspace_id, data_class=data_class, reason="litigation", note="confidential matter X-77",
                    placed_at=NOW))
    s.flush()


def ads_lead(s: Session, workspace_id: str, lead_id: str, age_days: float, **extra) -> None:
    s.add(AdsLead(meta_lead_id=lead_id, workspace_id=workspace_id, name="Lead Person", phone="+919800000000", answers={"q": "a"},
                  qualified=True, passes_screening=True, created_at=NOW - timedelta(days=age_days), **extra))
    s.flush()


def count(s: Session, model, *where) -> int:
    return s.scalar(select(func.count()).select_from(model).where(*where)) or 0


# ============================================================================================ registry and inventory
def test_every_column_of_every_purge_target_is_classified_as_pii_or_kept():
    """A new column on a purgeable table fails here until someone decides whether it is personal data."""
    from app.models import Base

    for cls in classes.CLASSES:
        for target in cls.targets:
            columns = {c.name for c in Base.metadata.tables[target.table].columns}
            assert set(target.pii) | set(target.kept) == columns, target.table
            assert not set(target.pii) & set(target.kept)
            assert set(target.anonymise) <= set(target.pii)
            if "anonymise" in cls.actions:
                assert set(target.anonymise) == set(target.pii), target.table


def test_the_registry_and_docs_cover_every_table_and_mandatory_classes_cannot_be_configured():
    from pathlib import Path

    from app.models import Base

    assert set(classes.TABLE_CLASS) == set(Base.metadata.tables)  # a new table fails here until it is classified
    assert set(classes.TABLE_CLASS.values()) <= set(classes.BY_NAME)
    doc = (Path(__file__).resolve().parents[2] / "docs" / "PRIVACY.md").read_text(encoding="utf-8")
    missing = [name for name in Base.metadata.tables if f"`{name}`" not in doc]
    assert missing == []
    assert set(classes.MANDATORY_DELETION_CLASSES) == {"provider_credentials", "provider_identity_links", "provider_profile",
                                                       "provider_webhook_payloads"}
    assert all(v is None for v in classes.RETENTION_FLOORS.values())  # no invented periods (D-1)
    for name in classes.MANDATORY_DELETION_CLASSES + ("advertising_journal", "credential_evidence", "deletion_receipts"):
        with pytest.raises(Exception, match="No policy can be set"):
            policies.validate(name, "retain", None)


# ============================================================================================ policies
@pytest.mark.parametrize("data_class, action, days, message", [
    ("nope", "delete", None, "No policy can be set"),
    ("lead_pii", "retain", 30, "A retain policy has no period"),
    ("lead_pii", "delete", 0, "between 1 and"),
    ("lead_pii", "delete", -5, "between 1 and"),
    ("lead_pii", "delete", 36501, "between 1 and"),
    ("lead_pii", "delete", True, "whole number"),
    ("audience_content", "anonymise", None, "not supported"),
    ("platform_content", "delete", 30, "not purged by age"),
])
def test_policy_values_are_strictly_validated(data_class, action, days, message):
    with pytest.raises(Exception, match=message):
        policies.validate(data_class, action, days)


def test_more_destructive_changes_need_the_typed_class_and_a_reference_and_are_audited(connection, live):
    with session(connection) as s:
        bind_workspace(s, DEV_WORKSPACE)
        kwargs = dict(workspace_id=DEV_WORKSPACE, member_id=OWNER, data_class="lead_pii")
        with pytest.raises(Exception, match="Type the data class name"):
            policies.set_policy(s, action="delete", retain_days=365, approval_reference="LEGAL-1", confirm=None, **kwargs)
        with pytest.raises(Exception, match="approval reference"):
            policies.set_policy(s, action="delete", retain_days=365, approval_reference=" ", confirm="lead_pii", **kwargs)
        row = policies.set_policy(s, action="delete", retain_days=365, approval_reference="LEGAL-1", confirm="lead_pii", **kwargs)
        assert (row.action, row.retain_days, row.version, row.approval_reference) == ("delete", 365, 1, "LEGAL-1")
        with pytest.raises(Exception, match="Type the data class name"):  # shorter period = more destructive
            policies.set_policy(s, action="delete", retain_days=30, approval_reference="LEGAL-2", confirm=None, **kwargs)
        row = policies.set_policy(s, action="retain", retain_days=None, approval_reference=None, confirm=None, **kwargs)  # gentler: at once
        assert (row.action, row.retain_days, row.version) == ("retain", None, 2)
        with pytest.raises(Exception, match="changed since"):
            policies.set_policy(s, action="retain", retain_days=None, approval_reference=None, confirm=None, expected_version=1, **kwargs)
        events = list(s.scalars(select(ActivityEvent).where(ActivityEvent.payload["type"].astext == "PRIVACY_POLICY_CHANGED")))
        assert [e.payload["more_destructive"] for e in events if e.payload["data_class"] == "lead_pii"].count(True) == 1


def test_policy_routes_enforce_roles_and_strict_bodies(connection, live, client_as):
    owner, admin, editor = client_as(OWNER), client_as(ADMIN), client_as(EDITOR)
    body = {"action": "delete", "retainDays": 400, "approvalReference": "LEGAL-9", "confirm": "lead_pii"}
    assert editor.get(api("/privacy")).status_code == 403
    assert editor.get(api("/privacy/retention/preview")).status_code == 403
    assert admin.get(api("/privacy")).status_code == 200
    assert admin.put(api("/privacy/policies/lead_pii"), json=body).status_code == 403
    assert admin.post(api("/privacy/holds"), json={"reason": "litigation"}).status_code == 403
    assert owner.put(api("/privacy/policies/lead_pii"), json={**body, "retainDays": "400"}).status_code == 422  # no coercion
    assert owner.put(api("/privacy/policies/lead_pii"), json={**body, "table": "users"}).status_code == 422     # no extra fields
    assert owner.put(api("/privacy/policies/provider_credentials"), json={"action": "retain"}).status_code == 422
    assert owner.put(api("/privacy/policies/lead_pii"), json=body).json()["retainDays"] == 400
    overview = admin.get(api("/privacy")).json()
    lead = next(c for c in overview["classes"] if c["name"] == "lead_pii")
    assert lead["policy"]["retainDays"] == 400 and overview["purgeEnabled"] is False and overview["canManage"] is False
    assert {c["effectiveAction"] for c in overview["classes"] if c["kind"] == "configurable" and c["name"] != "lead_pii"} == {"retain"}


# ============================================================================================ previews and purges
def test_unconfigured_classes_retain_everything_and_cannot_be_purged(connection, live, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        ads_lead(s, DEV_WORKSPACE, "old-1", 4000)
        bind_workspace(s, DEV_WORKSPACE)
        assert {c["status"] for c in retention.preview(s, on)["classes"]} == {"retain"}
        with pytest.raises(Exception, match="No approved retention period"):
            retention.execute(s, on, "lead_pii", member_id=OWNER, trigger="manual")
        policy(s, DEV_WORKSPACE, "lead_pii", "delete", None)  # delete on request, but no period: still no time-based purge
        assert retention.plan(s, on, "lead_pii").status == "no_period"
        assert count(s, AdsLead, AdsLead.meta_lead_id == "old-1") == 1


def test_purges_are_switched_off_by_default_by_api_and_by_schedule(connection, live, settings, client_as):
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "lead_pii", "delete", 30)
        ads_lead(s, DEV_WORKSPACE, "old-2", 400)
        s.commit()
    owner = client_as(OWNER)
    preview = next(c for c in owner.get(api("/privacy/retention/preview")).json()["classes"] if c["data_class"] == "lead_pii")
    assert preview["status"] == "ready" and preview["eligible"] >= 1
    response = owner.post(api("/privacy/retention/run"), json={"dataClass": "lead_pii", "digest": preview["digest"],
                                                               "cutoff": preview["cutoff"], "confirm": "lead_pii"})
    assert response.status_code == 403 and response.json()["error"]["details"]["reason"] == "purge_disabled"
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    assert retention.run_scheduled(factory, settings) == {"skipped": "disabled"}
    with session(connection) as s:
        assert count(s, AdsLead, AdsLead.meta_lead_id == "old-2") == 1


def test_only_rows_strictly_older_than_the_cutoff_in_this_workspace_are_purged_and_audited(connection, live, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        add_workspace(s)
        policy(s, DEV_WORKSPACE, "lead_pii", "delete", 30)
        policy(s, OTHER, "lead_pii", "delete", 30)
        ads_lead(s, DEV_WORKSPACE, "older", 30 + 1 / 86400)   # one second past the cutoff
        ads_lead(s, DEV_WORKSPACE, "exact", 30)               # exactly at the cutoff: kept
        ads_lead(s, DEV_WORKSPACE, "newer", 29)
        ads_lead(s, OTHER, "other-old", 400)                  # another workspace: never touched from this one
        demo_lead = s.scalar(select(text("id")).select_from(text("leads")).where(text("workspace_id = :w AND is_demo")).params(w=DEV_WORKSPACE))
        s.execute(text("UPDATE leads SET created_at = :t WHERE id = :i"), {"t": NOW - timedelta(days=400), "i": demo_lead})
        bind_workspace(s, DEV_WORKSPACE)
        before = count(s, AdsLead)
        the_plan = retention.plan(s, on, "lead_pii", now=NOW)
        result = retention.execute(s, on, "lead_pii", member_id=OWNER, trigger="manual", now=NOW)
        assert result.status == "purged" and result.counts["ads_leads"] == the_plan.tables[0].eligible
        remaining = set(s.scalars(select(AdsLead.meta_lead_id)))
        assert {"exact", "newer"} <= remaining and "older" not in remaining
        assert count(s, AdsLead) == before - the_plan.tables[0].eligible
        assert s.scalar(text("SELECT count(*) FROM leads WHERE id = :i"), {"i": demo_lead}) == 1  # demo rows are never purged
        audit = s.scalars(select(ActivityEvent).where(ActivityEvent.payload["type"].astext == "PRIVACY_PURGE")).all()
        assert audit and audit[-1].payload["counts"]["ads_leads"] == result.counts["ads_leads"]
        assert "Lead Person" not in json.dumps(audit[-1].payload)
        s.commit()
    with session(connection) as s:
        assert count(s, AdsLead, AdsLead.meta_lead_id == "other-old") == 1


def test_the_messages_policy_also_purges_the_dm_responders_copy_of_old_dms(connection, live, settings):
    """main's DM Responder keeps its own copy of DMs (direct_messages); a delete policy for customer messages covers it."""
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        add_workspace(s)
        policy(s, DEV_WORKSPACE, "messages", "delete", 30)
        policy(s, OTHER, "messages", "delete", 30)
        for workspace_id, mid, age_days in ((DEV_WORKSPACE, "dm-old", 31), (DEV_WORKSPACE, "dm-new", 29), (OTHER, "dm-other-old", 400)):
            s.add(DirectMessage(id=f"dm_{mid}", workspace_id=workspace_id, platform="instagram", account_id="ig-acct", thread_id="igsid-1",
                                mid=mid, direction="in", text="private dm text", sent_at=NOW - timedelta(days=age_days)))
        s.flush()
        bind_workspace(s, DEV_WORKSPACE)
        planned = {t.table: t.eligible for t in retention.plan(s, on, "messages", now=NOW).tables}
        assert planned["direct_messages"] == 1
        result = retention.execute(s, on, "messages", member_id=OWNER, trigger="manual", now=NOW)
        assert result.status == "purged" and result.counts["direct_messages"] == 1
        assert set(s.scalars(select(DirectMessage.mid).where(DirectMessage.workspace_id == DEV_WORKSPACE))) == {"dm-new"}
        audit = s.scalars(select(ActivityEvent).where(ActivityEvent.payload["type"].astext == "PRIVACY_PURGE")).all()
        assert audit and "private dm text" not in json.dumps(audit[-1].payload)
        s.commit()
    with session(connection) as s:
        assert count(s, DirectMessage, DirectMessage.mid == "dm-other-old") == 1  # another workspace: never touched from this one


def test_a_preview_changes_nothing_and_matches_the_purge_on_the_same_snapshot(connection, live, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "audience_content", "delete", 10)
        fb_page(s, DEV_WORKSPACE, "p-prev", "fb-prev")
        ig_connection(s, DEV_WORKSPACE, "c-prev", "ig-prev")
        for cid in ("igc-c-prev", "igc-keep"):
            s.add(CommentClassification(id=f"cls-{cid}", source="instagram", comment_id=cid, text_hash="h", classifier_version="v1",
                                        sentiment="neutral", intent="other", lead_signal=False, priority="low", uncertainty=False,
                                        explanation="x", workspace_id=DEV_WORKSPACE))
        s.flush()
        bind_workspace(s, DEV_WORKSPACE)
        snapshot = (count(s, FacebookComment), count(s, InstagramComment), count(s, ActivityEvent))
        preview = retention.preview(s, on)
        assert (count(s, FacebookComment), count(s, InstagramComment), count(s, ActivityEvent)) == snapshot
        planned = next(c for c in preview["classes"] if c["data_class"] == "audience_content")
        assert "ids" not in json.dumps(planned) and "comment text" not in json.dumps(preview)
        result = retention.execute(s, on, "audience_content", member_id=OWNER, trigger="manual",
                                   expected_digest=planned["digest"], cutoff=datetime.fromisoformat(planned["cutoff"]))
        assert sum(result.counts.values()) == planned["eligible"] >= 2
        assert count(s, CommentClassification, CommentClassification.comment_id == "igc-c-prev") == 0  # derived row went too
        assert count(s, CommentClassification, CommentClassification.comment_id == "igc-keep") == 1


def test_classifications_of_purged_comments_are_removed_and_demo_comments_stay(connection, live, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "audience_content", "delete", 1)
        demo_comments = s.scalar(text("SELECT count(*) FROM comments WHERE workspace_id = :w AND is_demo"), {"w": DEV_WORKSPACE})
        s.execute(text("UPDATE comments SET received_at = :t WHERE workspace_id = :w"), {"t": NOW - timedelta(days=400), "w": DEV_WORKSPACE})
        bind_workspace(s, DEV_WORKSPACE)
        planned = retention.plan(s, on, "audience_content", now=NOW)
        assert next(t for t in planned.tables if t.table == "comments").eligible == 0  # sample rows are never purged
        retention.execute(s, on, "audience_content", member_id=OWNER, trigger="manual", now=NOW)
        assert s.scalar(text("SELECT count(*) FROM comments WHERE workspace_id = :w AND is_demo"), {"w": DEV_WORKSPACE}) == demo_comments


def test_anonymise_removes_contact_fields_and_keeps_qualification(connection, live, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "lead_pii", "anonymise", 30)
        ads_lead(s, DEV_WORKSPACE, "anon-1", 90)
        s.add(AdsWebsiteSignup(signup_id="su-1", workspace_id=DEV_WORKSPACE, mobile="9800000001", name="Signup Person",
                               shop_address="Shop 1", extra={"k": "v"}, attribution_tier="fbclid_only", created_at=NOW - timedelta(days=90)))
        s.flush()
        bind_workspace(s, DEV_WORKSPACE)
        assert retention.execute(s, on, "lead_pii", member_id=OWNER, trigger="manual", now=NOW).status == "purged"
        lead = s.scalar(select(AdsLead).where(AdsLead.meta_lead_id == "anon-1"))
        assert (lead.name, lead.phone, lead.answers, lead.qualified) == (None, None, {}, True)
        signup = s.scalar(select(AdsWebsiteSignup).where(AdsWebsiteSignup.signup_id == "su-1"))
        assert (signup.mobile, signup.name, signup.shop_address, signup.attribution_tier) == (None, None, None, "fbclid_only")
        assert retention.plan(s, on, "lead_pii", now=NOW).tables[0].eligible == 0  # already anonymised: idempotent


def _live_lead(s: Session, lead_id: str, handle: str, age_days: float) -> None:
    campaign_id = s.scalar(select(Campaign.id).where(Campaign.workspace_id == DEV_WORKSPACE).limit(1))
    s.add(Lead(id=lead_id, workspace_id=DEV_WORKSPACE, campaign_id=campaign_id, name="Live Lead", handle=handle, location="Testpur",
               score=50, status="new", source="comment", last_contact_label="never", first_message="call me on 98000",
               phone_masked="98•••00", is_demo=False, created_at=NOW - timedelta(days=age_days)))
    s.flush()


def test_anonymising_many_workspace_leads_removes_their_ai_summaries_and_matches_the_preview(connection, live, settings):
    """Regression (found in Unit 8 validation): every anonymised handle was "" under a per-workspace unique index, so a
    second lead made the whole run fail; and the AI summary written from the lead's details stayed behind."""
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "lead_pii", "anonymise", 30)
        _live_lead(s, "u8-lead-1", "u8_handle_one", 90)
        _live_lead(s, "u8-lead-2", "u8_handle_two", 90)
        _live_lead(s, "u8-lead-new", "u8_handle_new", 5)
        for lid in ("u8-lead-1", "u8-lead-new"):
            s.add(LeadAISummary(id=f"sum-{lid}", workspace_id=DEV_WORKSPACE, lead_id=lid, input_hash="h", version="v1",
                                summary="Live Lead from Testpur wants a call", follow_up_reason="r", suggested_next_action="a",
                                uncertainty="low"))
        s.flush()
        bind_workspace(s, DEV_WORKSPACE)
        planned = {t.table: t.eligible for t in retention.plan(s, on, "lead_pii", now=NOW).tables}
        assert planned["leads"] == 2 and planned["lead_ai_summaries"] == 1
        result = retention.execute(s, on, "lead_pii", member_id=OWNER, trigger="manual", now=NOW)
        assert result.status == "purged"
        assert {k: v for k, v in result.counts.items() if v} == {k: v for k, v in planned.items() if v}  # AC-P0-6c
        rows = {lead.id: lead for lead in s.scalars(select(Lead).where(Lead.id.like("u8-lead-%")))}
        assert rows["u8-lead-1"].handle != rows["u8-lead-2"].handle and rows["u8-lead-1"].handle.startswith("anon-")
        assert (rows["u8-lead-1"].name, rows["u8-lead-1"].first_message, rows["u8-lead-1"].phone_masked) == ("", "", None)
        assert rows["u8-lead-new"].name == "Live Lead"  # newer than the cutoff
        assert s.get(LeadAISummary, "sum-u8-lead-1") is None and s.get(LeadAISummary, "sum-u8-lead-new") is not None
        again = {t.table: t.eligible for t in retention.plan(s, on, "lead_pii", now=NOW).tables}
        assert again["leads"] == 0 and again["lead_ai_summaries"] == 0  # idempotent


def test_a_plan_over_the_cap_deletes_nothing_and_notifies_the_owner(connection, live, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True, "privacy_purge_max_rows": 2})
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "lead_pii", "delete", 30)
        for i in range(3):
            ads_lead(s, DEV_WORKSPACE, f"cap-{i}", 90)
        bind_workspace(s, DEV_WORKSPACE)
        result = retention.execute(s, on, "lead_pii", member_id=None, trigger="schedule", now=NOW)
        assert result.status == "cap_exceeded" and result.counts == {}
        assert count(s, AdsLead, AdsLead.meta_lead_id.like("cap-%")) == 3
        notes = s.scalars(select(Notification).where(Notification.event_type == "privacy.purge_cap_exceeded")).all()
        assert notes and {n.recipient_member_id for n in notes} == {OWNER}


def test_a_hold_or_a_policy_change_after_the_preview_stops_the_run(connection, live, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "lead_pii", "delete", 30)
        ads_lead(s, DEV_WORKSPACE, "held-1", 90)
        bind_workspace(s, DEV_WORKSPACE)
        planned = retention.plan(s, on, "lead_pii", now=NOW)
        policies.place_hold(s, workspace_id=DEV_WORKSPACE, member_id=OWNER, data_class=None, reason="investigation", note="internal")
        result = retention.execute(s, on, "lead_pii", member_id=OWNER, trigger="manual", expected_digest=planned.digest,
                                   cutoff=datetime.fromisoformat(planned.cutoff), now=NOW)
        assert result.status == "held" and count(s, AdsLead, AdsLead.meta_lead_id == "held-1") == 1
        s.execute(update(LegalHold).values(released_at=NOW))
        s.execute(update(DataRetentionPolicy).where(DataRetentionPolicy.data_class == "lead_pii").values(retain_days=60, version=2))
        with pytest.raises(Exception, match="changed since the preview"):
            retention.execute(s, on, "lead_pii", member_id=OWNER, trigger="manual", expected_digest=planned.digest,
                              cutoff=datetime.fromisoformat(planned.cutoff), now=NOW)
        assert count(s, AdsLead, AdsLead.meta_lead_id == "held-1") == 1


def test_demo_workspaces_are_never_purged(connection, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "lead_pii", "delete", 30)
        bind_workspace(s, DEV_WORKSPACE)  # the seeded workspace is a demo workspace
        assert retention.plan(s, on, "lead_pii").status == "demo_excluded"
        with pytest.raises(Exception, match="Demo workspaces are never purged"):
            retention.execute(s, on, "lead_pii", member_id=OWNER, trigger="manual")


def test_an_interrupted_purge_rolls_back_and_the_next_run_completes(connection, live, settings, monkeypatch):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        policy(s, DEV_WORKSPACE, "lead_pii", "delete", 30)
        ads_lead(s, DEV_WORKSPACE, "crash-1", 90)
        s.commit()
    real = retention._apply

    def crash(db, *args):
        real(db, *args)
        raise RuntimeError("worker lost")

    monkeypatch.setattr(retention, "_apply", crash)
    with session(connection) as s:
        bind_workspace(s, DEV_WORKSPACE)
        with pytest.raises(RuntimeError):
            retention.execute(s, on, "lead_pii", member_id=None, trigger="schedule", now=NOW)
        s.rollback()
    with session(connection) as s:
        assert count(s, AdsLead, AdsLead.meta_lead_id == "crash-1") == 1  # nothing half-deleted
    monkeypatch.setattr(retention, "_apply", real)
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    assert retention.run_scheduled(factory, on).get("purged") == 1
    with session(connection) as s:
        assert count(s, AdsLead, AdsLead.meta_lead_id == "crash-1") == 0


def test_concurrent_purges_of_one_class_are_single_flight(engine, settings):
    """Real PostgreSQL, two connections: while one transaction holds the class lock, a second run is refused at once."""
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    race = "ws-u8-race"
    factory = sessionmaker(bind=engine)
    with factory() as s:
        add_workspace(s, race)
        policy(s, race, "lead_pii", "delete", 30)
        s.commit()
    try:
        with factory() as first, factory() as second:
            bind_workspace(first, race)
            assert policies.take_class_lock(first, race, "lead_pii", wait=False)
            bind_workspace(second, race)
            with pytest.raises(Exception, match="already running"):
                retention.execute(second, on, "lead_pii", member_id=None, trigger="schedule")
            second.rollback()
            first.rollback()
        with factory() as s:
            bind_workspace(s, race)
            assert retention.execute(s, on, "lead_pii", member_id=None, trigger="schedule").status == "nothing_due"
            s.rollback()
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM workspaces WHERE id = :w"), {"w": race})


def test_holds_are_scoped_released_only_when_enabled_and_audited(connection, live, settings):
    with session(connection) as s:
        bind_workspace(s, DEV_WORKSPACE)
        with pytest.raises(Exception, match="configurable data class"):
            policies.place_hold(s, workspace_id=DEV_WORKSPACE, member_id=OWNER, data_class="provider_credentials", reason="other", note=None)
        placed = policies.place_hold(s, workspace_id=DEV_WORKSPACE, member_id=OWNER, data_class="lead_pii", reason="regulatory", note="n")
        assert policies.active_holds(s, "lead_pii") == 1 and policies.active_holds(s, "audience_content") == 0
        with pytest.raises(Exception, match="switched off"):
            policies.release_hold(s, settings, member_id=OWNER, hold_id=placed.id, confirm="RELEASE HOLD", note="done")
        enabled = settings.model_copy(update={"privacy_hold_release_enabled": True})
        with pytest.raises(Exception, match="Type RELEASE HOLD"):
            policies.release_hold(s, enabled, member_id=OWNER, hold_id=placed.id, confirm="release", note="done")
        with pytest.raises(Exception, match="Say why"):
            policies.release_hold(s, enabled, member_id=OWNER, hold_id=placed.id, confirm="RELEASE HOLD", note=" ")
        policies.release_hold(s, enabled, member_id=OWNER, hold_id=placed.id, confirm="RELEASE HOLD", note="matter closed")
        assert policies.active_holds(s, "lead_pii") == 0
        kinds = [e.payload["type"] for e in s.scalars(select(ActivityEvent).where(ActivityEvent.payload["type"].astext.like("LEGAL_HOLD_%")))]
        assert kinds.count("LEGAL_HOLD_PLACED") == 1 and kinds.count("LEGAL_HOLD_RELEASED") == 1
        s.commit()
    with session(connection) as s:
        add_workspace(s)  # another workspace's hold is invisible from this workspace
        s.commit()
    with session(connection) as s:
        hold(s, OTHER, None, "hold-other")
        bind_workspace(s, DEV_WORKSPACE)
        assert policies.active_holds(s) == 0
        with pytest.raises(Exception, match="not found|Legal hold"):
            policies.release_hold(s, enabled, member_id=OWNER, hold_id="hold-other", confirm="RELEASE HOLD", note="x")


def test_protected_advertising_and_revocation_evidence_is_reported_and_never_planned(connection, live, settings):
    with session(connection) as s:
        s.add(AdsOperation(id="aop_u8_unknown01", workspace_id=DEV_WORKSPACE, target_key="draft:x", operation="pause", state="unknown",
                           idempotency_key="u8k", request_fingerprint="x" * 64))
        s.add(CredentialRevocation(id="rev_u8_unknown01", workspace_id=DEV_WORKSPACE, connection_kind="facebook_page", connection_id="p",
                                   connection_label="Page", contract="facebook_user_permissions", state="unknown"))
        s.flush()
        bind_workspace(s, DEV_WORKSPACE)
        preview = retention.preview(s, settings)
        assert preview["protected"] == {"unresolved_advertising_operations": 1, "open_or_unknown_revocations": 1}
        planned_tables = {t["table"] for c in preview["classes"] for t in c["tables"]}
        assert not planned_tables & {"ads_operations", "credential_revocations", "activity_events", "instagram_data_deletion_requests"}


# ============================================================================================ signed deletion
def fb_delete(connection, settings, user: str, **extra):
    from app.services.facebook import signed as fb

    with session(connection) as s:
        receipt = fb.handle_data_deletion(s, settings, signed({"user_id": user, **extra}, FB_SECRET))
        s.commit()
        return receipt.confirmation_code


def ig_delete(connection, settings, user: str, **extra):
    from app.services.instagram import connections as ig

    with session(connection) as s:
        receipt = ig.handle_data_deletion(s, settings, signed({"user_id": user, **extra}, IG_SECRET))
        s.commit()
        return receipt.confirmation_code


def test_facebook_deletion_applies_mandatory_classes_everywhere_and_each_workspace_policy(connection, settings, anon_client):
    with session(connection) as s:
        add_workspace(s)
        fb_page(s, DEV_WORKSPACE, "p-a", "fb-shared")
        fb_page(s, OTHER, "p-b", "fb-shared")
        policy(s, DEV_WORKSPACE, "audience_content", "delete")
        policy(s, DEV_WORKSPACE, "platform_content", "delete")
        s.commit()
    code = fb_delete(connection, settings, "fb-shared")
    with session(connection) as s:
        for pid in ("p-a", "p-b"):
            page = s.get(FacebookPage, pid)
            assert page.token_ciphertext is None and page.provider_user_id is None and page.status == "expired"
        assert count(s, FacebookComment, FacebookComment.page_id == "p-a") == 0 and count(s, FacebookPost, FacebookPost.page_id == "p-a") == 0
        assert count(s, FacebookComment, FacebookComment.page_id == "p-b") == 1  # the other workspace's policy: retain
        receipt = s.get(InstagramDataDeletionRequest, code)
        assert receipt.state == "partially_retained" and receipt.connections_affected == 2
        assert receipt.outcome["audience_content"] == {"deleted": 1, "anonymised": 0, "retained": 1, "reasons": ["policy"]}
        assert receipt.outcome["provider_credentials"]["deleted"] == 2 and receipt.outcome["lead_pii"]["reasons"] == ["not_linked_to_identity"]
        assert deletion.workspace_view(receipt, OTHER)["classes"][0]  # each workspace sees its part
        assert {c["dataClass"]: c["retained"] for c in deletion.workspace_view(receipt, DEV_WORKSPACE)["classes"]}["audience_content"] == 0
    public = anon_client.get(api(f"/integrations/facebook/data-deletion/{code}")).json()
    assert public["status"] == "partially_completed" and public["state"] == "partially_retained"
    blob = json.dumps(public)
    for secret in ("fb-shared", OTHER, DEV_WORKSPACE, "Page p-a", "Commenter Name", "pg-p-b"):
        assert secret not in blob
    assert "backups" in public["scope"]


def test_administrator_views_and_previews_carry_counts_and_codes_only(connection, live, settings, client_as):
    """AC-P8-R: the overview (with this workspace's part of a receipt) and the preview name no person, provider identity,
    content, confirmation code or other workspace."""
    with session(connection) as s:
        add_workspace(s)
        fb_page(s, DEV_WORKSPACE, "p-a", "fb-shared")
        fb_page(s, OTHER, "p-b", "fb-shared")
        policy(s, DEV_WORKSPACE, "audience_content", "delete", 30)
        ads_lead(s, DEV_WORKSPACE, "lead-r", 90)
        s.commit()
    code = fb_delete(connection, settings, "fb-shared")
    owner = client_as(OWNER)
    overview = owner.get(api("/privacy"))
    preview = owner.get(api("/privacy/retention/preview"))
    assert overview.status_code == 200 and preview.status_code == 200
    assert len(overview.json()["deletionRequests"]) == 1
    blob = json.dumps(overview.json()) + json.dumps(preview.json())
    for secret in ("fb-shared", code, OTHER, "Page p-a", "pg-p-a", "Commenter Name", "comment text", "Lead Person", "+919800000000", "lead-r"):
        assert secret not in blob, secret


def test_a_legal_hold_keeps_the_configurable_part_and_never_the_credentials(connection, settings):
    with session(connection) as s:
        fb_page(s, DEV_WORKSPACE, "p-h", "fb-held")
        policy(s, DEV_WORKSPACE, "audience_content", "delete")
        policy(s, DEV_WORKSPACE, "platform_content", "delete")
        hold(s, DEV_WORKSPACE, "audience_content")
        ig_connection(s, DEV_WORKSPACE, "c-h", "ig-held")
        s.commit()
    fb_code, ig_code = fb_delete(connection, settings, "fb-held"), ig_delete(connection, settings, "ig-held")
    with session(connection) as s:
        assert s.get(FacebookPage, "p-h").token_ciphertext is None
        assert count(s, FacebookComment, FacebookComment.page_id == "p-h") == 1 and count(s, FacebookPost, FacebookPost.page_id == "p-h") == 1
        fb_receipt = s.get(InstagramDataDeletionRequest, fb_code)
        assert fb_receipt.outcome["audience_content"]["reasons"] == ["legal_hold"]
        assert fb_receipt.outcome["platform_content"]["reasons"] == ["dependency"]  # posts would cascade to held comments
        assert count(s, InstagramToken, InstagramToken.connection_id == "c-h") == 0
        assert count(s, InstagramMedia, InstagramMedia.connection_id == "c-h") == 1 and count(s, InstagramComment, InstagramComment.connection_id == "c-h") == 1
        conn = s.get(InstagramConnection, "c-h")
        assert (conn.username, conn.name, conn.provider_user_id, conn.status) == ("deleted", None, None, "disconnected")
        ig_receipt = s.get(InstagramDataDeletionRequest, ig_code)
        assert ig_receipt.state == "partially_retained" and ig_receipt.outcome["provider_webhook_payloads"]["deleted"] == 1
        public = json.dumps(deletion.public_view(ig_receipt, "instagram"))
        assert "X-77" not in public and "litigation" not in public  # hold details never leave the workspace


def test_instagram_deletion_removes_grant_content_by_default_and_completes(connection, settings):
    with session(connection) as s:
        ig_connection(s, DEV_WORKSPACE, "c-d", "ig-default")
        s.commit()
    code = ig_delete(connection, settings, "ig-default")
    with session(connection) as s:
        assert count(s, InstagramMedia, InstagramMedia.connection_id == "c-d") == 0
        assert count(s, InstagramComment, InstagramComment.connection_id == "c-d") == 0
        assert count(s, MetaWebhookEvent, MetaWebhookEvent.id == "wh-c-d") == 0
        receipt = s.get(InstagramDataDeletionRequest, code)
        assert receipt.state == "completed" and receipt.outcome["audience_content"]["deleted"] == 1


def test_a_replayed_request_returns_its_receipt_and_never_erases_a_later_reconnection(connection, settings):
    from app.services.facebook import signed as fb

    request = signed({"user_id": "fb-replay"}, FB_SECRET)
    with session(connection) as s:
        fb_page(s, DEV_WORKSPACE, "p-r1", "fb-replay")
        first = fb.handle_data_deletion(s, settings, request).confirmation_code
        s.commit()
    with session(connection) as s:
        fb_page(s, DEV_WORKSPACE, "p-r2", "fb-replay")  # the person reconnects later
        again = fb.handle_data_deletion(s, settings, request).confirmation_code
        s.commit()
    with session(connection) as s:
        assert again == first and s.get(FacebookPage, "p-r2").token_ciphertext == "cipher"
        assert count(s, InstagramDataDeletionRequest, InstagramDataDeletionRequest.provider_user_hash == deletion.digest("fb-replay")) == 1


def test_a_request_never_removes_a_connection_made_after_it_was_issued(connection, settings):
    with session(connection) as s:
        fb_page(s, DEV_WORKSPACE, "p-late", "fb-late", connected_at=NOW)
        s.commit()
    code = fb_delete(connection, settings, "fb-late", issued_at=int((NOW - timedelta(days=1)).timestamp()))
    with session(connection) as s:
        assert s.get(FacebookPage, "p-late").token_ciphertext == "cipher"
        assert s.get(InstagramDataDeletionRequest, code).state == "pending"


def test_unmatched_requests_stay_pending_once_and_are_applied_only_to_connections_older_than_the_request(connection, settings):
    code = fb_delete(connection, settings, "fb-unknown")
    assert fb_delete(connection, settings, "fb-unknown", issued_at=1) == code  # no duplicate pending receipt
    with session(connection) as s:
        receipt = s.get(InstagramDataDeletionRequest, code)
        assert receipt.state == "pending" and receipt.completed_at is None and receipt.connections_affected == 0
        requested = receipt.requested_at
        fb_page(s, DEV_WORKSPACE, "p-old", None, connected_at=requested - timedelta(days=5))
        fb_page(s, DEV_WORKSPACE, "p-new", "fb-unknown", connected_at=requested + timedelta(days=1))
        s.commit()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    assert reapply.run(factory, settings)["applied"] == 0  # only a later grant carries the identity: not applied
    with session(connection) as s:
        s.execute(update(FacebookPage).where(FacebookPage.id == "p-old").values(provider_user_id="fb-unknown"))  # backfilled identity
        s.commit()
    assert reapply.run(factory, settings)["applied"] == 1
    with session(connection) as s:
        assert s.get(FacebookPage, "p-old").token_ciphertext is None
        assert s.get(FacebookPage, "p-new").token_ciphertext == "cipher"
        assert s.get(InstagramDataDeletionRequest, code).state in ("completed", "partially_retained")


@pytest.mark.parametrize("request_value", [
    None, "", "no-dot", "a.b", "x" * 9000,
    signed({"user_id": "fb-x"}, "wrong-secret"),
    signed({"user_id": "fb-x"}, IG_SECRET),            # the other app's secret
    signed({"user_id": "fb-x"}, FB_SECRET, "HMAC-SHA1"),
    signed({}, FB_SECRET),
])
def test_invalid_signed_requests_are_rejected_without_a_receipt(connection, settings, request_value):
    from app.services.facebook import signed as fb

    with session(connection) as s:
        before = count(s, InstagramDataDeletionRequest)
        with pytest.raises(Exception, match="could not be verified"):
            fb.handle_data_deletion(s, settings, request_value)
        assert count(s, InstagramDataDeletionRequest) == before


def test_deletions_and_purges_never_touch_unresolved_operations_or_unknown_revocations(connection, live, settings):
    on = settings.model_copy(update={"privacy_purge_enabled": True})
    with session(connection) as s:
        fb_page(s, DEV_WORKSPACE, "p-ev", "fb-ev")
        for name in ("audience_content", "platform_content"):
            policy(s, DEV_WORKSPACE, name, "delete", 1 if name == "audience_content" else None)
        s.add(AdsOperation(id="aop_u8_unresolv1", workspace_id=DEV_WORKSPACE, target_key="draft:y", operation="activate",
                           state="reconciliation_required", idempotency_key="u8k2", request_fingerprint="y" * 64))
        s.add(CredentialRevocation(id="rev_u8_unknown02", workspace_id=DEV_WORKSPACE, connection_kind="facebook_page", connection_id="p-ev",
                                   connection_label="Page", contract="facebook_user_permissions", state="unknown", grant_hash="g" * 64))
        s.commit()
    fb_delete(connection, settings, "fb-ev")
    with session(connection) as s:
        bind_workspace(s, DEV_WORKSPACE)
        retention.execute(s, on, "audience_content", member_id=OWNER, trigger="manual")
        s.commit()
    with session(connection) as s:
        assert s.get(AdsOperation, "aop_u8_unresolv1").state == "reconciliation_required"
        assert s.get(CredentialRevocation, "rev_u8_unknown02").state == "unknown"


def test_unknown_receipt_codes_reveal_nothing(anon_client):
    responses = [anon_client.get(api(f"/integrations/{p}/data-deletion/{'ab' * 12}")) for p in ("facebook", "instagram")]
    assert [r.status_code for r in responses] == [404, 404]
    assert {r.json()["error"]["code"] for r in responses} == {"not_found"}


def test_legacy_receipts_read_as_before(connection, anon_client):
    with session(connection) as s:
        s.add(InstagramDataDeletionRequest(confirmation_code="ab12" * 6, provider_user_hash="h" * 64, requested_at=NOW, completed_at=NOW,
                                           connections_affected=1, provider="instagram"))
        s.add(InstagramDataDeletionRequest(confirmation_code="cd34" * 6, provider_user_hash="h" * 64, requested_at=NOW, completed_at=None,
                                           connections_affected=0, provider="instagram"))
        s.commit()
    done = anon_client.get(api(f"/integrations/instagram/data-deletion/{'ab12' * 6}")).json()
    pending = anon_client.get(api(f"/integrations/instagram/data-deletion/{'cd34' * 6}")).json()
    assert (done["status"], done["detail"]) == ("completed", "Instagram integration data associated with this request was deleted.")
    assert pending["status"] == "pending" and pending["completedAt"] is None and pending["classes"] is None


def test_concurrent_identical_requests_produce_one_receipt_and_one_deletion(engine, settings):
    """Real PostgreSQL: two callbacks with the same signed request race; the grant lock serializes them and the second
    returns the first's receipt."""
    from app.services.facebook import signed as fb

    race = "ws-u8-delrace"
    factory = sessionmaker(bind=engine)
    with factory() as s:
        add_workspace(s, race)
        fb_page(s, race, "p-race", "fb-race")
        s.commit()
    request, codes, errors = signed({"user_id": "fb-race"}, FB_SECRET), [], []

    def call():
        with factory() as s:
            try:
                codes.append(fb.handle_data_deletion(s, settings, request).confirmation_code)
                s.commit()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
                s.rollback()

    try:
        threads = [threading.Thread(target=call) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        assert errors == [] and len(set(codes)) == 1
        with factory() as s:
            assert count(s, InstagramDataDeletionRequest, InstagramDataDeletionRequest.provider_user_hash == deletion.digest("fb-race")) == 1
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM instagram_data_deletion_requests WHERE provider_user_hash = :h"), {"h": deletion.digest("fb-race")})
            c.execute(text("DELETE FROM workspaces WHERE id = :w"), {"w": race})


# ============================================================================================ migration
def test_migration_keeps_policies_holds_and_receipt_outcomes_across_a_rollback(engine, db_url):
    """Populated upgrade path: downgrade refuses while a hold is active (nothing changes); with only released holds it keeps
    policies, hold history and receipt outcomes in holding tables, and re-upgrade restores them with no schema drift."""
    from alembic import command
    from sqlalchemy import inspect

    from .conftest import alembic_config

    cfg = alembic_config(db_url)
    ws = "ws-u8-migrate"
    with sessionmaker(bind=engine)() as s:
        add_workspace(s, ws)
        policy(s, ws, "lead_pii", "delete", 400)
        hold(s, ws, "lead_pii", "hold-u8-mig")
        s.add(InstagramDataDeletionRequest(confirmation_code="ef56" * 6, provider_user_hash="m" * 64, requested_at=NOW, completed_at=NOW,
                                           provider="facebook", state="partially_retained", outcome={"lead_pii": {"retained": 1}},
                                           workspace_outcomes={ws: {}}, request_digest="d" * 64))
        s.commit()
    try:
        with pytest.raises(Exception, match="legal hold"):
            command.downgrade(cfg, "c6e301ae482d")
        with engine.connect() as c:
            # The refused downgrade rolls back as a whole (one transaction), so the database stays at the current head.
            assert set(c.execute(text("SELECT version_num FROM alembic_version")).scalars()) == {"f1a3c5e7b9d2"}
        with engine.begin() as c:
            c.execute(text("UPDATE legal_holds SET released_at = now() WHERE id = 'hold-u8-mig'"))
        command.downgrade(cfg, "c6e301ae482d")
        with engine.connect() as c:
            names = set(inspect(c).get_table_names())
            assert {"_held_data_retention_policies", "_held_legal_holds", "_held_receipt_extensions"} <= names
            assert "data_retention_policies" not in names
            assert {fk["referred_table"] for fk in inspect(c).get_foreign_keys("_held_legal_holds")} == {"workspaces", "team_members"}
            assert c.execute(text("SELECT completed_at IS NOT NULL FROM instagram_data_deletion_requests WHERE confirmation_code = :c"),
                             {"c": "ef56" * 6}).scalar() is True
        # Held evidence still points at its workspace and receipt, so going further down (which drops those tables) is refused
        # by the database and the whole downgrade rolls back: nothing is orphaned or lost.
        with pytest.raises(Exception, match="depend"):
            command.downgrade(cfg, "base")
        with engine.connect() as c:
            # c6e301ae482d is on V1's migration branch; main's branch (head d5f1b7c3e9a2) stays applied: one row per branch.
            assert set(c.execute(text("SELECT version_num FROM alembic_version")).scalars()) == {"c6e301ae482d", "d5f1b7c3e9a2"}
            assert {"_held_data_retention_policies", "_held_legal_holds", "_held_receipt_extensions", "workspaces"} <= set(
                inspect(c).get_table_names())
            assert c.execute(text("SELECT count(*) FROM _held_data_retention_policies WHERE workspace_id = :w"), {"w": ws}).scalar() == 1
    finally:
        command.upgrade(cfg, "head")
        with engine.begin() as c:
            assert c.execute(text("SELECT retain_days FROM data_retention_policies WHERE workspace_id = :w"), {"w": ws}).scalar() == 400
            assert c.execute(text("SELECT released_at IS NOT NULL FROM legal_holds WHERE id = 'hold-u8-mig'")).scalar() is True
            row = c.execute(text("SELECT state, request_digest FROM instagram_data_deletion_requests WHERE confirmation_code = :c"),
                            {"c": "ef56" * 6}).one()
            assert tuple(row) == ("partially_retained", "d" * 64)
            assert "_held_receipt_extensions" not in inspect(c).get_table_names()
            c.execute(text("DELETE FROM instagram_data_deletion_requests WHERE confirmation_code = :c"), {"c": "ef56" * 6})
            c.execute(text("DELETE FROM workspaces WHERE id = :w"), {"w": ws})
    command.check(cfg)


def test_migration_with_nothing_to_keep_leaves_no_holding_tables(engine, db_url):
    """Empty upgrade path: with no policy, hold or receipt outcome the downgrade just drops what it added (so a downgrade to
    base leaves an empty schema), and re-upgrade recreates the tables with no drift."""
    from alembic import command
    from sqlalchemy import inspect

    from .conftest import alembic_config

    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM data_retention_policies")).scalar() == 0
        assert c.execute(text("SELECT count(*) FROM legal_holds")).scalar() == 0
    cfg = alembic_config(db_url)
    try:
        command.downgrade(cfg, "c6e301ae482d")
        with engine.connect() as c:
            names = set(inspect(c).get_table_names())
            assert not {n for n in names if n.startswith("_held_")}
            assert not {"data_retention_policies", "legal_holds"} & names
            assert "state" not in {col["name"] for col in inspect(c).get_columns("instagram_data_deletion_requests")}
    finally:
        command.upgrade(cfg, "head")
    command.check(cfg)


def test_unmatched_backlog_does_not_starve_newer_receipts(connection, settings):
    """PRIV-1: with more pending receipts than one run takes, later runs reach the ones not yet checked."""
    codes = [fb_delete(connection, settings, f"fb-backlog-{i}") for i in range(3)]
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")

    def checked() -> set[str]:
        with session(connection) as s:
            return {c for c in codes if s.get(InstagramDataDeletionRequest, c).last_checked_at is not None}

    assert reapply.run(factory, settings, limit=2)["checked"] == 2
    first = checked()
    assert len(first) == 2
    assert reapply.run(factory, settings, limit=2)["checked"] == 2
    assert checked() == set(codes)  # the receipt left out of the first run was checked in the second
    with session(connection) as s:
        assert all(s.get(InstagramDataDeletionRequest, c).state == "pending" for c in codes)  # still honestly pending
