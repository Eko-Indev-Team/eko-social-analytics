"""Live data only: the Comments page reads real Instagram comments (GET /comments/live), the old sample summary never
404s, and Kiosk Application Form applicants are listed on the Leads page (GET /leads/unified, kind "kiosk")."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import AdsWebsiteSignup, CommentClassification, InstagramComment, InstagramConnection, InstagramMedia
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api
from .test_isolation import OTHER, other_workspace  # noqa: F401 — imported fixture

IG_SCOPES = ["instagram_business_basic", "instagram_business_manage_insights", "instagram_business_manage_comments"]


def _add_comment(s: Session, cid: str, *, conn: str, media: str, text: str, username: str, hours_ago: float,
                 parent: str | None = None, hidden: bool | None = None, workspace: str = DEV_WORKSPACE) -> None:
    now = utcnow()
    s.add(InstagramComment(id=cid, workspace_id=workspace, connection_id=conn, media_id=media, ig_comment_id=f"ig-{cid}",
                           parent_ig_comment_id=parent, text=text, username=username, like_count=1, hidden=hidden,
                           commented_at=now - timedelta(hours=hours_ago), first_seen_at=now, last_seen_at=now))


@pytest.fixture
def live_comments(connection):
    """Two posts on one connected account (5 comments, one AI-labelled and one reviewed), plus a disconnected account."""
    now = utcnow()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(InstagramConnection(id="igc_live1", workspace_id=DEV_WORKSPACE, ig_user_id="ig-live1", username="ekobharat", status="connected",
                                  granted_scopes=IG_SCOPES, connected_at=now - timedelta(days=3), last_synced_at=now - timedelta(minutes=5)))
        s.add(InstagramConnection(id="igc_gone", workspace_id=DEV_WORKSPACE, ig_user_id="ig-gone", username="old_account",
                                  status="disconnected", granted_scopes=IG_SCOPES, connected_at=now - timedelta(days=30)))
        s.flush()
        s.add(InstagramMedia(id="igm_reel", workspace_id=DEV_WORKSPACE, connection_id="igc_live1", ig_media_id="r1", caption="Become a CSP",
                             permalink="https://instagram.com/reel/r1", media_type="VIDEO", first_seen_at=now, last_seen_at=now))
        s.add(InstagramMedia(id="igm_post", workspace_id=DEV_WORKSPACE, connection_id="igc_live1", ig_media_id="p1", caption="Eko kiosk",
                             permalink="https://instagram.com/p/p1", media_type="IMAGE", first_seen_at=now, last_seen_at=now))
        s.add(InstagramMedia(id="igm_gone", workspace_id=DEV_WORKSPACE, connection_id="igc_gone", ig_media_id="g1", first_seen_at=now,
                             last_seen_at=now))
        s.flush()
        _add_comment(s, "igcm_1", conn="igc_live1", media="igm_reel", text="How do I apply?", username="asha_k", hours_ago=1)
        _add_comment(s, "igcm_2", conn="igc_live1", media="igm_reel", text="Thanks, applied", username="ravi", hours_ago=2,
                     parent="ig-igcm_1")
        _add_comment(s, "igcm_3", conn="igc_live1", media="igm_reel", text="Spam link", username="bot", hours_ago=3, hidden=True)
        _add_comment(s, "igcm_4", conn="igc_live1", media="igm_post", text="What is the investment?", username="meena", hours_ago=24 * 10)
        _add_comment(s, "igcm_5", conn="igc_live1", media="igm_post", text="Nice", username="kiran", hours_ago=5)
        _add_comment(s, "igcm_old", conn="igc_gone", media="igm_gone", text="old", username="x", hours_ago=1)
        s.flush()
        s.add(CommentClassification(id="cls_1", workspace_id=DEV_WORKSPACE, source="instagram", comment_id="igcm_1", text_hash="h1",
                                    classifier_version="v1", sentiment="neutral", intent="application", lead_signal=True, priority="high",
                                    uncertainty="low", explanation="asks how to apply"))
        s.add(CommentClassification(id="cls_4", workspace_id=DEV_WORKSPACE, source="instagram", comment_id="igcm_4", text_hash="h4",
                                    classifier_version="v1", sentiment="negative", intent="information", lead_signal=False,
                                    priority="medium", uncertainty="low", explanation="x", review_status="corrected",
                                    reviewed_sentiment="positive", reviewed_lead_signal=True))
        s.commit()


def test_live_comments_lists_real_comments_with_post_and_ai_label(client, live_comments):
    body = client.get(api("/comments/live")).json()
    assert body["connectedAccounts"] == 1 and body["commentsPermission"] is True and body["lastSyncedAt"]
    ids = [i["id"] for i in body["items"]]
    assert ids == ["igcm_1", "igcm_2", "igcm_3", "igcm_5", "igcm_4"]  # newest first; the disconnected account is left out
    assert body["total"] == 5
    first = body["items"][0]
    assert first["accountUsername"] == "ekobharat" and first["mediaCaption"] == "Become a CSP"
    assert first["mediaPermalink"] == "https://instagram.com/reel/r1" and first["text"] == "How do I apply?"
    assert first["ai"] == {"classificationId": "cls_1", "sentiment": "neutral", "intent": "application", "leadSignal": True,
                           "priority": "high", "reviewStatus": "unreviewed"}
    reviewed = next(i for i in body["items"] if i["id"] == "igcm_4")
    assert reviewed["ai"]["sentiment"] == "positive" and reviewed["ai"]["leadSignal"] is True  # the human review wins
    assert next(i for i in body["items"] if i["id"] == "igcm_5")["ai"] is None
    assert body["stats"] == {"total": 5, "last7Days": 4, "replies": 1, "hidden": 1, "aiLabelled": 2, "positive": 1, "neutral": 1,
                             "negative": 0, "leadSignals": 2, "posts": 2}
    assert body["posts"] == [{"mediaId": "igm_reel", "caption": "Become a CSP", "comments": 3},
                             {"mediaId": "igm_post", "caption": "Eko kiosk", "comments": 2}]


def test_live_comments_filters_and_paging(client, live_comments):
    assert [i["id"] for i in client.get(api("/comments/live?mediaId=igm_post")).json()["items"]] == ["igcm_5", "igcm_4"]
    assert [i["id"] for i in client.get(api("/comments/live?q=APPL")).json()["items"]] == ["igcm_1", "igcm_2"]
    assert [i["id"] for i in client.get(api("/comments/live?q=meena")).json()["items"]] == ["igcm_4"]
    assert [i["id"] for i in client.get(api("/comments/live?sentiment=positive")).json()["items"]] == ["igcm_4"]
    page = client.get(api("/comments/live?limit=2&offset=2")).json()
    assert [i["id"] for i in page["items"]] == ["igcm_3", "igcm_5"] and page["total"] == 5 and page["stats"]["total"] == 5
    assert client.get(api("/comments/live?sentiment=angry")).status_code == 422
    assert client.get(api("/comments/live?limit=500")).status_code == 422


def test_live_comments_with_nothing_connected_is_empty_not_an_error(empty_client):
    body = empty_client.get(api("/comments/live")).json()
    assert body["items"] == [] and body["total"] == 0 and body["connectedAccounts"] == 0 and body["commentsPermission"] is False
    assert body["stats"]["total"] == 0 and body["posts"] == []


def test_live_comments_are_workspace_scoped(client_as, other_workspace, live_comments):  # noqa: F811
    bob = client_as("mem-bob", workspace_id=OTHER, user_id="usr_bob")
    body = bob.get(api("/comments/live")).json()
    assert body["items"] == [] and body["connectedAccounts"] == 0


def test_live_comments_need_a_session(anon_client):
    assert anon_client.get(api("/comments/live")).status_code == 401


def test_comment_summary_is_null_without_a_stored_summary(client, empty_client):
    response = empty_client.get(api("/comments/summary"))
    assert response.status_code == 200 and response.json() is None


def test_comment_summary_still_returned_for_the_sample_workspace(client):
    body = client.get(api("/comments/summary")).json()
    assert body["totalComments"] > 0


# ============================================================================== Kiosk form applicants on /leads/unified
@pytest.fixture
def kiosk_signups(connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(AdsWebsiteSignup(workspace_id=DEV_WORKSPACE, signup_id="501", mobile="+919800001501", name="Kiosk Applicant One",
                               submitted_at="2026-12-20T10:00:00+05:30", shop_address="12 Market Road", attribution_tier="campaign_matched",
                               matched_campaign_name="Kiosk December"))
        s.add(AdsWebsiteSignup(workspace_id=DEV_WORKSPACE, signup_id="502", mobile=None, name="Kiosk Applicant Two",
                               submitted_at="2026-12-21T09:00:00+05:30"))
        s.commit()


def test_kiosk_applicants_are_listed_masked_like_ad_leads(client, viewer_client, kiosk_signups):
    body = client.get(api("/leads/unified?pageSize=200")).json()
    assert body["counts"]["kiosk"] == 2 and body["counts"]["all"] == body["total"]
    kiosk = client.get(api("/leads/unified?platform=kiosk")).json()
    assert kiosk["total"] == 2 and kiosk["counts"]["kiosk"] == 2
    first, second = kiosk["items"]
    assert first["id"] == "kiosk:502" and second["id"] == "kiosk:501"  # newest first
    assert second["kind"] == "kiosk" and second["platform"] is None and second["sourceLabel"] == "Kiosk form"
    # 501 came from a Meta ad (campaign matched via fbclid) without its platform: also counted under Facebook.
    assert second["attribution"]["metaAd"] is True and second["attribution"]["countedUnder"] == "facebook"
    assert first["attribution"]["metaAd"] is False and first["attribution"]["countedUnder"] is None
    assert second["name"] == "Kiosk Applicant One" and second["phoneMasked"] == "•••••• 1501" and second["campaignName"] == "Kiosk December"
    assert second["location"] is None and second["pincode"] is None  # the shop address is never listed here
    assert "12 Market Road" not in str(kiosk) and "+919800001501" not in str(kiosk)
    assert first["phoneMasked"] is None
    # A viewer (no ads:leads) sees no names and cannot search by them.
    masked = viewer_client.get(api("/leads/unified?platform=kiosk")).json()
    assert [i["name"] for i in masked["items"]] == [None, None]
    assert viewer_client.get(api("/leads/unified?platform=kiosk&q=Applicant One")).json()["total"] == 0
    assert client.get(api("/leads/unified?platform=kiosk&q=Applicant One")).json()["total"] == 1
    # Kiosk applicants have no pipeline status, so a status filter leaves them out.
    assert all(i["kind"] != "kiosk" for i in client.get(api("/leads/unified?status=new&pageSize=200")).json()["items"])


def test_kiosk_configured_flag_follows_the_signup_admin_settings(client):
    assert client.get(api("/leads/unified")).json()["kioskConfigured"] is False
    settings = client.app.state.settings
    original = (settings.eko_signup_admin_base_url, settings.eko_signup_admin_user, settings.eko_signup_admin_password)
    try:
        settings.eko_signup_admin_base_url = "https://form.example/eko-kiosk"
        settings.eko_signup_admin_user = "reader"
        settings.eko_signup_admin_password = "not-a-real-password"
        assert client.get(api("/leads/unified")).json()["kioskConfigured"] is True
    finally:
        settings.eko_signup_admin_base_url, settings.eko_signup_admin_user, settings.eko_signup_admin_password = original
