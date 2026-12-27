"""Unit 10 (P1-2 slices A + B, AC-P1-2a/c/d): the Content library and Comments of a live workspace read the synced tables.

Synthetic rows only (as the existing syncs would store them); Meta is never called. Covers: metric status semantics
(reported / unavailable / not_applicable, never a fabricated 0), the latest insight snapshot, server-side filters,
counts, sorting and paging, the detail view and its history, workspace isolation, demo/live separation and roles.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.models import CommentClassification, FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection, InstagramMedia, InstagramMediaInsight
from app.models.enums import IgConnectionStatus

from .conftest import DEV_WORKSPACE, api, make_workspace_live
from .test_isolation import OTHER, other_workspace  # noqa: F401  (shared second-tenant fixture)
from .test_live_data_isolation import demo_ids, strings_in

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
SYNC_IG = datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc)
SYNC_FB = datetime(2026, 12, 16, 7, 30, tzinfo=timezone.utc)


def _ig_connection(s: Session, ws: str, cid: str, username: str, *, status=IgConnectionStatus.connected, synced=SYNC_IG) -> None:
    s.add(InstagramConnection(id=cid, workspace_id=ws, ig_user_id=f"1784{cid}", username=username, status=status, granted_scopes=[],
                              connected_at=T0 - timedelta(days=30), last_synced_at=synced))
    s.flush()


def _media(s: Session, ws: str, conn: str, mid: str, posted: datetime | None, *, caption: str, media_type="IMAGE", product="FEED",
           likes: int | None = None, comments: int | None = None, removed: bool = False) -> None:
    s.add(InstagramMedia(id=mid, workspace_id=ws, connection_id=conn, ig_media_id=f"ig{mid}", media_type=media_type, media_product_type=product,
                         caption=caption, permalink=f"https://www.instagram.com/p/{mid}/", posted_at=posted, like_count=likes,
                         comments_count=comments, first_seen_at=SYNC_IG - timedelta(days=5), last_seen_at=SYNC_IG,
                         removed_at=SYNC_IG if removed else None))
    s.flush()


def _snapshot(s: Session, ws: str, mid: str, at: datetime, values: dict[str, int | None]) -> None:
    for metric, value in values.items():
        s.add(InstagramMediaInsight(workspace_id=ws, media_id=mid, metric=metric, period="lifetime", value=value,
                                    status="ok" if value is not None else "unavailable", captured_at=at, api_version="v26.0"))
    s.flush()


def _page(s: Session, ws: str, pid: str, name: str, *, status="connected", synced=SYNC_FB) -> None:
    s.add(FacebookPage(id=pid, workspace_id=ws, page_id=f"10{pid}", name=name, status=status, connected_at=T0 - timedelta(days=30),
                       last_synced_at=synced))
    s.flush()


def _post(s: Session, ws: str, page: str, pid: str, created: datetime, *, message: str, status="published", likes=None, comments=None,
          shares=None, reach=None, impressions=None) -> None:
    s.add(FacebookPost(id=pid, workspace_id=ws, page_id=page, fb_post_id=f"10{page}_{pid}", message=message, permalink=f"https://facebook.com/{pid}",
                       created_time=created, type="added_photos", likes=likes, comments=comments, shares=shares, reach=reach,
                       impressions=impressions, status=status, last_synced_at=SYNC_FB))
    s.flush()


@pytest.fixture
def synced(connection):
    """A live dev workspace with synced rows on both platforms (its seeded sample rows stay demo rows)."""
    make_workspace_live(connection)
    ws = DEV_WORKSPACE
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        _ig_connection(s, ws, "igc_u10a", "eko_india")
        _media(s, ws, "igc_u10a", "igm_u10_reel", T0 + timedelta(days=3), caption="Become an Eko CSP 100% online", media_type="VIDEO",
               product="REELS", likes=120, comments=None)
        _media(s, ws, "igc_u10a", "igm_u10_img", T0 + timedelta(days=1), caption="Village banking day", likes=40, comments=6)
        _media(s, ws, "igc_u10a", "igm_u10_carousel", T0 + timedelta(days=2), caption="Steps to apply", media_type="CAROUSEL_ALBUM",
               likes=None, comments=2)
        _media(s, ws, "igc_u10a", "igm_u10_gone", T0 + timedelta(days=4), caption="Deleted on Instagram", likes=1, comments=1, removed=True)
        _media(s, ws, "igc_u10a", "igm_u10_undated", None, caption="No timestamp from Meta")
        # Two snapshots of the reel: only the newest one is shown; reach was not returned in it (unavailable, never 0).
        _snapshot(s, ws, "igm_u10_reel", SYNC_IG - timedelta(days=2), {"views": 900, "reach": 700, "shares": 3, "saved": 4, "total_interactions": 150})
        _snapshot(s, ws, "igm_u10_reel", SYNC_IG, {"views": 1500, "reach": None, "shares": 9, "saved": 11, "total_interactions": 160})
        _snapshot(s, ws, "igm_u10_img", SYNC_IG, {"views": 300, "reach": 250, "shares": 0, "saved": 1, "total_interactions": 47})
        _page(s, ws, "fbp_u10", "Eko India")
        _post(s, ws, "fbp_u10", "fbpo_u10_a", T0 + timedelta(days=2, hours=5), message="Eko CSP camp in Patna", likes=30, comments=4, shares=2,
              reach=900, impressions=1300)
        _post(s, ws, "fbp_u10", "fbpo_u10_b", T0 + timedelta(hours=2), message="Old post, no insights", likes=5, comments=0)
        _post(s, ws, "fbp_u10", "fbpo_u10_sched", T0 + timedelta(days=9), message="Scheduled", status="scheduled")
        # Comments (newest first: ig c3, fb f2, ig c2 (reply), fb f1, ig c1).
        for cid, media, text, user, at, parent, hidden, likes in (
            ("igcm_u10_1", "igm_u10_img", "How do I apply?", "ramesh_k", T0 + timedelta(days=1, hours=1), None, False, 2),
            ("igcm_u10_2", "igm_u10_img", "DM us please", "eko_india", T0 + timedelta(days=1, hours=3), "igcm_u10_1_meta", False, None),
            ("igcm_u10_3", "igm_u10_reel", "Spam link here", "spam_bot", T0 + timedelta(days=3, hours=4), None, True, None),
        ):
            s.add(InstagramComment(id=cid, workspace_id=ws, connection_id="igc_u10a", media_id=media, ig_comment_id=f"m{cid}",
                                   parent_ig_comment_id=parent, text=text, username=user, like_count=likes, hidden=hidden, commented_at=at,
                                   first_seen_at=SYNC_IG, last_seen_at=SYNC_IG))
        for cid, post, text, author, at, parent, from_page, hidden in (
            ("fbcm_u10_1", "fbpo_u10_a", "Where is the camp?", "Sita Devi", T0 + timedelta(days=2, hours=6), None, False, False),
            ("fbcm_u10_2", "fbpo_u10_a", "At the block office", None, T0 + timedelta(days=2, hours=7), "fbcm_u10_1_meta", True, False),
        ):
            s.add(FacebookComment(id=cid, workspace_id=ws, page_id="fbp_u10", post_id=post, fb_comment_id=f"m{cid}", parent_id=parent,
                                  author_name=author, from_page=from_page, message=text, created_time=at, like_count=None, is_hidden=hidden))
        s.flush()
        s.commit()
    return ws


@pytest.fixture
def other_synced(connection, other_workspace):  # noqa: F811
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        _ig_connection(s, OTHER, "igc_u10other", "other_brand")
        _media(s, OTHER, "igc_u10other", "igm_u10_other", T0 + timedelta(days=5), caption="Other workspace secret", likes=999, comments=99)
        s.add(InstagramComment(id="igcm_u10_other", workspace_id=OTHER, connection_id="igc_u10other", media_id="igm_u10_other",
                               ig_comment_id="mother", text="Other workspace comment", username="other_user", commented_at=T0 + timedelta(days=6),
                               first_seen_at=SYNC_IG, last_seen_at=SYNC_IG))
        _page(s, OTHER, "fbp_u10other", "Other Page")
        _post(s, OTHER, "fbp_u10other", "fbpo_u10_other", T0 + timedelta(days=6), message="Other page post", likes=1)
        s.commit()
    return OTHER


def _content(client, **params):
    response = client.get(api("/content/synced"), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _comments(client, **params):
    response = client.get(api("/comments/synced"), params=params)
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------------------------------------------------------ content: list
def test_content_lists_synced_items_of_both_platforms_newest_first(client, synced):
    body = _content(client)
    ids = [i["id"] for i in body["items"]]
    # Removed Instagram media and scheduled Facebook posts are not in the library; undated items go last.
    assert ids == ["igm_u10_reel", "fbpo_u10_a", "igm_u10_carousel", "igm_u10_img", "fbpo_u10_b", "igm_u10_undated"]
    assert body["total"] == 6 and body["counts"] == {"all": 6, "instagram": 4, "facebook": 2}
    assert body["page"] == 1 and body["pageSize"] == 24
    assert all(i["source"] == "synced" for i in body["items"])
    assert {(x["platform"], x["id"], x["status"]) for x in body["sources"]} == {("instagram", "igc_u10a", "connected"), ("facebook", "fbp_u10", "connected")}
    assert body["lastSyncedAt"].startswith("2026-12-16T07:30")


def test_metric_statuses_never_turn_missing_values_into_zero(client, synced):
    items = {i["id"]: i for i in _content(client)["items"]}
    reel = items["igm_u10_reel"]
    assert reel["platform"] == "instagram" and reel["format"] == "reel" and reel["accountName"] == "@eko_india"
    m = reel["metrics"]
    assert m["views"] == {"value": 1500, "status": "reported", "capturedAt": m["views"]["capturedAt"]}  # newest snapshot, not 900
    assert m["reach"] == {"value": None, "status": "unavailable", "capturedAt": None}  # not returned in the newest snapshot
    assert m["likes"]["value"] == 120 and m["likes"]["status"] == "reported"
    assert m["comments"] == {"value": None, "status": "unavailable", "capturedAt": None}
    assert m["impressions"]["status"] == "not_applicable" and m["impressions"]["value"] is None
    assert m["saves"]["value"] == 11 and m["totalInteractions"]["value"] == 160
    img = items["igm_u10_img"]["metrics"]
    assert img["shares"] == {"value": 0, "status": "reported", "capturedAt": img["shares"]["capturedAt"]}  # a real reported zero stays 0
    carousel = items["igm_u10_carousel"]["metrics"]  # no insight snapshot synced yet
    assert all(carousel[k]["status"] == "unavailable" and carousel[k]["value"] is None for k in ("views", "reach", "shares", "saves", "likes"))
    fb = items["fbpo_u10_a"]["metrics"]
    assert fb["reach"]["value"] == 900 and fb["impressions"]["value"] == 1300
    assert fb["views"]["status"] == fb["saves"]["status"] == fb["totalInteractions"]["status"] == "not_applicable"
    old = items["fbpo_u10_b"]["metrics"]
    assert old["reach"]["status"] == "unavailable" and old["shares"]["status"] == "unavailable" and old["comments"]["value"] == 0


def test_filters_counts_and_search_run_on_the_server(client, synced):
    body = _content(client, platform="facebook")
    assert [i["id"] for i in body["items"]] == ["fbpo_u10_a", "fbpo_u10_b"]
    assert body["total"] == 2 and body["counts"] == {"all": 6, "instagram": 4, "facebook": 2}  # counts describe the filtered set
    assert [i["id"] for i in _content(client, format="reel")["items"]] == ["igm_u10_reel"]
    assert [i["id"] for i in _content(client, format="carousel")["items"]] == ["igm_u10_carousel"]
    assert [i["id"] for i in _content(client, format="post")["items"]] == ["fbpo_u10_a", "fbpo_u10_b"]
    body = _content(client, q="csp")
    assert [i["id"] for i in body["items"]] == ["igm_u10_reel", "fbpo_u10_a"] and body["counts"] == {"all": 2, "instagram": 1, "facebook": 1}
    assert [i["id"] for i in _content(client, q="100%")["items"]] == ["igm_u10_reel"]  # % is a literal, not a wildcard
    assert _content(client, q="_")["total"] == 0


def test_sorting_by_a_metric_puts_unavailable_values_last_in_both_directions(client, synced):
    desc = [i["id"] for i in _content(client, sort="reach", direction="desc")["items"]]
    assert desc[:2] == ["fbpo_u10_a", "igm_u10_img"]
    asc = [i["id"] for i in _content(client, sort="reach", direction="asc")["items"]]
    assert asc[:2] == ["igm_u10_img", "fbpo_u10_a"]
    assert set(desc[2:]) == set(asc[2:]) == {"igm_u10_reel", "igm_u10_carousel", "fbpo_u10_b", "igm_u10_undated"}
    likes = [i["id"] for i in _content(client, sort="likes")["items"]]
    assert likes[:4] == ["igm_u10_reel", "igm_u10_img", "fbpo_u10_a", "fbpo_u10_b"]
    assert _content(client, sort="postedAt", direction="asc")["items"][0]["id"] == "fbpo_u10_b"


def test_paging_is_complete_and_disjoint(client, synced):
    pages = [_content(client, pageSize=4, page=n) for n in (1, 2, 3)]
    ids = [i["id"] for p in pages for i in p["items"]]
    assert [len(p["items"]) for p in pages] == [4, 2, 0]
    assert len(ids) == len(set(ids)) == 6 and all(p["total"] == 6 for p in pages)


@pytest.mark.parametrize("params", [{"pageSize": 101}, {"page": 0}, {"sort": "engagementRate"}, {"platform": "tiktok"}, {"format": "story2"},
                                    {"direction": "up"}])
def test_invalid_query_is_rejected(client, synced, params):
    assert client.get(api("/content/synced"), params=params).status_code == 422


# ------------------------------------------------------------------------------------------------ content: detail
def test_instagram_detail_has_the_stored_history_oldest_first(client, synced):
    response = client.get(api("/content/synced/igm_u10_reel"))
    assert response.status_code == 200
    body = response.json()
    assert body["item"]["metrics"]["views"]["value"] == 1500 and body["historyAvailable"] is True
    views = [(h["value"], h["status"]) for h in body["history"] if h["metric"] == "views"]
    assert views == [(900, "reported"), (1500, "reported")]
    assert [(h["value"], h["status"]) for h in body["history"] if h["metric"] == "reach"] == [(700, "reported"), (None, "unavailable")]
    assert {h["metric"] for h in body["history"]} == {"views", "reach", "shares", "saves", "total_interactions"}
    assert body["storedComments"] == 1


def test_facebook_detail_has_latest_values_only(client, synced):
    body = client.get(api("/content/synced/fbpo_u10_a")).json()
    assert body["item"]["platform"] == "facebook" and body["history"] == [] and body["historyAvailable"] is False
    assert body["storedComments"] == 2


@pytest.mark.parametrize("item_id", ["igm_u10_gone", "fbpo_u10_sched", "zz-unknown", "igm_u10_other", "fbpo_u10_other"])
def test_detail_404_for_removed_scheduled_unknown_and_other_workspace_items(client, synced, other_synced, item_id):
    assert client.get(api(f"/content/synced/{item_id}")).status_code == 404


# ------------------------------------------------------------------------------------------------ comments
def test_comments_one_list_for_both_platforms_newest_first(client, synced):
    body = _comments(client)
    assert [c["id"] for c in body["items"]] == ["igcm_u10_3", "fbcm_u10_2", "fbcm_u10_1", "igcm_u10_2", "igcm_u10_1"]
    assert body["total"] == 5 and body["counts"] == {"all": 5, "instagram": 3, "facebook": 2}
    by_id = {c["id"]: c for c in body["items"]}
    reply = by_id["igcm_u10_2"]
    assert reply["isReply"] is True and reply["fromAccount"] is True and reply["likeCount"] is None  # not returned → null, never 0
    assert reply["post"]["id"] == "igm_u10_img" and reply["post"]["permalink"].endswith("/igm_u10_img/")
    page_reply = by_id["fbcm_u10_2"]
    assert page_reply["author"] == "Eko India" and page_reply["fromAccount"] is True and page_reply["platform"] == "facebook"
    assert by_id["fbcm_u10_1"]["author"] == "Sita Devi" and by_id["fbcm_u10_1"]["syncedAt"].startswith("2026-12-16T07:30")
    assert by_id["igcm_u10_3"]["hidden"] is True and by_id["igcm_u10_3"]["source"] == "synced"


def test_comment_filters_and_paging(client, synced):
    assert [c["id"] for c in _comments(client, platform="facebook")["items"]] == ["fbcm_u10_2", "fbcm_u10_1"]
    body = _comments(client, platform="instagram")
    assert body["total"] == 3 and body["counts"] == {"all": 5, "instagram": 3, "facebook": 2}
    assert [c["id"] for c in _comments(client, postId="igm_u10_img")["items"]] == ["igcm_u10_2", "igcm_u10_1"]
    assert [c["id"] for c in _comments(client, hidden="true")["items"]] == ["igcm_u10_3"]
    assert [c["id"] for c in _comments(client, thread="top")["items"]] == ["igcm_u10_3", "fbcm_u10_1", "igcm_u10_1"]
    assert [c["id"] for c in _comments(client, thread="replies")["items"]] == ["fbcm_u10_2", "igcm_u10_2"]
    assert [c["id"] for c in _comments(client, q="sita")["items"]] == ["fbcm_u10_1"]  # author search
    assert [c["id"] for c in _comments(client, q="apply")["items"]] == ["igcm_u10_1"]
    pages = [_comments(client, pageSize=2, page=n) for n in (1, 2, 3)]
    ids = [c["id"] for p in pages for c in p["items"]]
    assert ids == ["igcm_u10_3", "fbcm_u10_2", "fbcm_u10_1", "igcm_u10_2", "igcm_u10_1"] and all(p["total"] == 5 for p in pages)
    assert client.get(api("/comments/synced"), params={"pageSize": 101}).status_code == 422
    assert client.get(api("/comments/synced"), params={"postId": "a b"}).status_code == 422


def test_live_comment_ai_summary_stays_unavailable(client, synced):
    assert client.get(api("/comments/summary")).status_code == 409


# ------------------------------------------------------------------------------------------------ isolation, demo, roles
def test_another_workspaces_synced_rows_never_appear(client, synced, other_synced):
    content = _content(client)
    comments = _comments(client)
    strings = set(strings_in(content)) | set(strings_in(comments))
    for leaked in ("igm_u10_other", "fbpo_u10_other", "igcm_u10_other", "igc_u10other", "fbp_u10other", "Other workspace secret", "Other Page"):
        assert leaked not in strings
    assert content["total"] == 6 and comments["total"] == 5
    assert _content(client, q="secret")["total"] == 0 and _comments(client, postId="igm_u10_other")["total"] == 0


def test_live_workspace_sees_synced_rows_and_never_demo_rows(client, connection, synced):
    ids = demo_ids(connection)
    assert len(ids) > 100
    for body in (_content(client), _comments(client), client.get(api("/content/synced/igm_u10_reel")).json()):
        found = {s for s in strings_in(body) if s in ids}
        assert found == set()
    assert client.get(api("/content")).json() == []  # the sample library stays sample-only (empty in a live workspace)


def test_demo_workspace_keeps_its_sample_library_and_has_no_synced_rows(client):
    sample = client.get(api("/content")).json()
    assert len(sample) > 0  # AC-P1-2d: unchanged demo data
    assert _content(client)["items"] == [] and _content(client)["total"] == 0
    assert _comments(client)["items"] == []


def test_viewer_can_read_and_anonymous_cannot(viewer_client, anon_client, synced):
    assert viewer_client.get(api("/content/synced")).status_code == 200
    assert viewer_client.get(api("/comments/synced")).status_code == 200
    assert anon_client.get(api("/content/synced")).status_code == 401
    assert anon_client.get(api("/comments/synced")).status_code == 401
    assert anon_client.get(api("/content/synced/igm_u10_reel")).status_code == 401


def test_disconnected_account_keeps_its_stored_rows_marked_disconnected(client, connection, synced):
    from sqlalchemy import update

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(InstagramConnection).where(InstagramConnection.id == "igc_u10a").values(status=IgConnectionStatus.disconnected))
        s.commit()
    body = _content(client)
    assert {x["id"]: x["status"] for x in body["sources"]}["igc_u10a"] == "disconnected"
    assert body["counts"]["instagram"] == 4


def test_synced_instagram_comments_carry_their_newest_ai_label_and_a_review_wins(client, synced, connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        old = datetime(2026, 12, 1, tzinfo=timezone.utc)
        s.add(CommentClassification(id="cc_u10_old", workspace_id=synced, source="instagram", comment_id="igcm_u10_1", text_hash="a" * 64,
                                    classifier_version="v1", sentiment="negative", intent="complaint", lead_signal=False, priority="low",
                                    uncertainty="low", explanation="t", created_at=old))
        s.add(CommentClassification(id="cc_u10_new", workspace_id=synced, source="instagram", comment_id="igcm_u10_1", text_hash="a" * 64,
                                    classifier_version="v2", sentiment="neutral", intent="eligibility_question", lead_signal=False,
                                    priority="high", uncertainty="low", explanation="t", review_status="corrected",
                                    reviewed_sentiment="positive", reviewed_lead_signal=True, created_at=old + timedelta(days=1)))
        s.commit()
    items = {c["id"]: c for c in _comments(client, pageSize=50)["items"]}
    ai = items["igcm_u10_1"]["ai"]
    assert ai["classificationId"] == "cc_u10_new" and ai["sentiment"] == "positive" and ai["intent"] == "eligibility_question"
    assert ai["leadSignal"] is True
    assert items["igcm_u10_2"]["ai"] is None  # not labelled yet
    assert all(c["ai"] is None for c in items.values() if c["platform"] == "facebook")  # no Facebook label stored here


def test_synced_facebook_comments_carry_their_ai_label_and_only_peoples_comments_are_classified(client, synced, connection):
    from app.services.intelligence.comments import _load

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(CommentClassification(id="cc_u10_fb", workspace_id=synced, source="facebook", comment_id="fbcm_u10_1", text_hash="b" * 64,
                                    classifier_version="v1", sentiment="neutral", intent="eligibility_question", lead_signal=True,
                                    priority="high", uncertainty="low", explanation="t"))
        # An Instagram label with the same id must not leak onto the Facebook comment.
        s.add(CommentClassification(id="cc_u10_fb_ig", workspace_id=synced, source="instagram", comment_id="fbcm_u10_2", text_hash="c" * 64,
                                    classifier_version="v1", sentiment="negative", intent="complaint", lead_signal=False,
                                    priority="low", uncertainty="low", explanation="t"))
        s.commit()
        loaded = [cid for cid, _ in _load(s, "facebook", None, 50) if cid.startswith("fbcm_u10")]
    assert loaded == ["fbcm_u10_1"]  # the Page's own reply is not sent to the model
    items = {c["id"]: c for c in _comments(client, pageSize=50)["items"]}
    ai = items["fbcm_u10_1"]["ai"]
    assert ai["classificationId"] == "cc_u10_fb" and ai["leadSignal"] is True and ai["intent"] == "eligibility_question"
    assert items["fbcm_u10_2"]["ai"] is None
