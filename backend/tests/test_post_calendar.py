"""Content calendar, repeating posts, Facebook video / multi-photo posts and the website-link first comment — against a
*fake* Graph API (no real Meta credentials, network or Page; every response is fabricated, shaped like the documented ones)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, parse_qsl, urlparse

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import ActivityEvent, FacebookPage, FacebookPost, FacebookVideoAsset, PostFirstComment, PostSeries, PostSeriesItem
from app.services.common import utcnow
from app.services.facebook.provider import FacebookClient
from app.services.instagram.crypto import TokenCipher
from app.services.post_calendar import links, series as series_service, tick
from app.services.post_calendar.first_comment import FB_MISSING

from .conftest import DEV_WORKSPACE, api
from .test_facebook import (  # noqa: F401 — fixtures
    JPEG, PAGE_ID, FakeGraph, connect, fb_app, fb_client_as, owner, page_by_meta_id, run_sync, synced, viewer,
)

pytestmark = [pytest.mark.filterwarnings("ignore::DeprecationWarning"), pytest.mark.usefixtures("live_dev_workspace")]

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 200


class SeriesGraph(FakeGraph):
    """FakeGraph that gives every new feed post its own id (a repeat makes many posts) and reports them live."""

    def __init__(self) -> None:
        super().__init__()
        self.n = 0
        self.live: set[str] = set()
        self.transport = httpx.MockTransport(self.route)

    def route(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.split("/")[2:]
        failing = any(request.url.path.endswith(s) and q for s, q in self.fail.items())
        if not failing and request.method == "POST" and parts and parts[-1] == "feed":
            self.calls.append(request)
            self.n += 1
            return httpx.Response(200, json={"id": f"{parts[0]}_{9100 + self.n}"})
        if not failing and request.method == "GET" and len(parts) == 1 and re.fullmatch(rf"{PAGE_ID}_91\d\d", parts[0]):
            self.calls.append(request)
            return httpx.Response(200, json={"id": parts[0], "permalink_url": f"https://facebook.com/{parts[0]}", "created_time": utcnow().strftime("%Y-%m-%dT%H:%M:%S+0000"),
                                             "is_published": parts[0] in self.live})
        return self.handle(request)


@pytest.fixture
def graph() -> SeriesGraph:
    return SeriesGraph()


def form(request: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(request.content.decode())


def tomorrow_ist(hour: int = 10) -> datetime:
    ist = timezone(timedelta(hours=5, minutes=30))
    day = (utcnow() + timedelta(days=1)).astimezone(ist).date()
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=ist)


def run_tick(app, graph: SeriesGraph) -> dict:
    settings = app.state.settings
    return tick.run(app.state.session_factory, settings,
                    facebook_client_factory=lambda: FacebookClient(settings, transport=graph.transport, sleep=lambda _s: None),
                    instagram_client_factory=None, cipher_factory=lambda: TokenCipher.from_settings(settings))


def fb_series(client, page_id: str, *, first: datetime, repeat: dict, message: str = "Daily tip from Eko", first_comment=None, **post):
    body = {"platform": "facebook", "pageId": page_id, "facebook": {"message": message, "scheduledAt": first.isoformat(), **post},
            "repeat": repeat}
    if first_comment is not None:
        body["firstComment"] = first_comment
    return client.post(api("/publishing/series"), json=body)


def items_of(connection, series_id: str) -> list[PostSeriesItem]:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        rows = list(s.scalars(select(PostSeriesItem).where(PostSeriesItem.series_id == series_id).order_by(PostSeriesItem.scheduled_at)))
        for r in rows:
            s.expunge(r)
        return rows


# ------------------------------------------------------------------------------------------------ rule expansion
def test_repeat_rules_expand_in_india_time_with_limits():
    first = tomorrow_ist(9)
    daily = series_service.expand(series_service.parse_rule({"frequency": "daily", "count": 5}), first)
    assert len(daily) == 5 and all((b - a) == timedelta(days=1) for a, b in zip(daily, daily[1:]))
    assert {d.astimezone(first.tzinfo).hour for d in daily} == {9}

    weekdays = series_service.expand(series_service.parse_rule({"frequency": "weekdays", "count": 10}), first)
    assert len(weekdays) == 10 and all(d.astimezone(first.tzinfo).weekday() < 5 for d in weekdays[1:])

    until = first.date() + timedelta(days=21)
    weekly = series_service.expand(series_service.parse_rule({"frequency": "weekly", "weekdays": [0, 3], "until": until.isoformat()}), first)
    assert all(d.astimezone(first.tzinfo).weekday() in (0, 3) for d in weekly[1:]) and weekly[-1].astimezone(first.tzinfo).date() <= until

    for raw, message in [({"frequency": "hourly", "count": 3}, "how often"), ({"frequency": "daily"}, "when the repeat ends"),
                         ({"frequency": "daily", "count": 3, "until": "2027-01-01"}, "when the repeat ends"),
                         ({"frequency": "weekly", "count": 3}, "day of the week"), ({"frequency": "daily", "count": 91}, "2 to 90")]:
        with pytest.raises(Exception, match=message):
            series_service.parse_rule(raw)
    with pytest.raises(Exception, match="more than 90"):
        series_service.expand(series_service.parse_rule({"frequency": "daily", "until": (first.date() + timedelta(days=120)).isoformat()}), first)
    with pytest.raises(Exception, match="before the first post"):
        series_service.expand(series_service.parse_rule({"frequency": "daily", "until": (first.date() - timedelta(days=1)).isoformat()}), first)


def test_tracking_link_carries_the_tags_the_kiosk_site_keeps_and_the_default_comment_passes_compliance():
    from app.agents.compliance_rules import check_content

    link = links.tracking_link("https://kiosk.eko.in/?bank=esaf&utm_source=old", "instagram", "igp_abc")
    url = urlparse(link)
    assert (url.scheme, url.netloc, url.path) == ("https", "kiosk.eko.in", "/")
    assert dict(parse_qsl(url.query)) == {"bank": "esaf", "utm_source": "instagram", "utm_medium": "organic", "utm_campaign": "nadia_post",
                                          "utm_content": "igp_abc", "placement": "instagram_organic"}
    assert "utm_term" not in url.query  # the Kiosk site drops utm_term
    assert links.render("Apply: {link}", "https://x") == "Apply: https://x" and links.render("Apply", "https://x") == "Apply https://x"
    assert [f for f in check_content(links.DEFAULT_COMMENT, {"channel": "post"}) if f["severity"] == "block"] == []


# ------------------------------------------------------------------------------------------------ repeating posts
def test_facebook_repeat_schedules_the_window_now_and_the_job_adds_the_rest(synced, graph, connection):
    owner, page_id = synced
    first = tomorrow_ist(10)
    r = fb_series(owner, page_id, first=first, repeat={"frequency": "daily", "count": 40})
    assert r.status_code == 201, r.text
    body = r.json()
    scheduled = [i for i in body["items"] if i["status"] == "scheduled"]
    pending = [i for i in body["items"] if i["status"] == "pending"]
    assert len(body["items"]) == 40 and 28 <= len(scheduled) <= 30 and len(scheduled) + len(pending) == 40
    feed_calls = [c for c in graph.calls if c.url.path.endswith(f"{PAGE_ID}/feed")]
    assert len(feed_calls) == len(scheduled)
    for call, item in zip(feed_calls, scheduled):
        f = form(call)
        assert f["published"] == ["false"] and f["message"] == ["Daily tip from Eko"]
        assert int(f["scheduled_publish_time"][0]) == int(datetime.fromisoformat(item["scheduledAt"]).timestamp())

    # the calendar shows the scheduled posts and the dates waiting for Meta's window, all tagged with the series
    cal = owner.get(api("/publishing/calendar"), params={"from": (utcnow() - timedelta(days=1)).isoformat(),
                                                         "to": (utcnow() + timedelta(days=45)).isoformat(), "platform": "facebook"}).json()
    ours = [i for i in cal["items"] if i["seriesId"] == body["id"]]
    assert len(ours) == 40 and sum(i["waitingForWindow"] for i in ours) == len(pending)
    assert all(i["reschedulable"] and i["editable"] for i in ours)

    # time passes: move the pending dates inside the window (and one into the past: missed)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        rows = list(s.scalars(select(PostSeriesItem).where(PostSeriesItem.series_id == body["id"], PostSeriesItem.status == "pending")
                              .order_by(PostSeriesItem.scheduled_at)))
        rows[0].scheduled_at = utcnow() - timedelta(hours=1)
        for n, row in enumerate(rows[1:]):
            row.scheduled_at = utcnow() + timedelta(days=2, hours=n)
        s.commit()
    result = run_tick(owner.app, graph)
    assert result["series"]["scheduled"] == len(pending) - 1 and result["series"]["failed"] == 1
    statuses = [i.status for i in items_of(connection, body["id"])]
    assert statuses.count("failed") == 1 and statuses.count("scheduled") == 39
    missed = next(i for i in items_of(connection, body["id"]) if i.status == "failed")
    assert missed.error_code == "missed"
    with Session(bind=connection) as s:
        assert s.get(PostSeries, body["id"]).status == "finished"
        assert s.scalar(select(ActivityEvent).where(ActivityEvent.title == "Repeating Post Scheduled")) is not None


def test_cancel_series_removes_every_future_post_on_meta_and_in_nadia(synced, graph, connection):
    owner, page_id = synced
    r = fb_series(owner, page_id, first=tomorrow_ist(), repeat={"frequency": "weekly", "weekdays": [0, 2, 4], "count": 30})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    scheduled = sum(1 for i in r.json()["items"] if i["status"] == "scheduled")
    deletes_before = graph.count("", "DELETE")
    c = owner.post(api(f"/publishing/series/{sid}/cancel"))
    assert c.status_code == 200, c.text
    assert c.json() == {"id": sid, "status": "cancelled", "cancelled": 30, "kept": 0}
    assert graph.count("", "DELETE") - deletes_before == scheduled
    assert {i.status for i in items_of(connection, sid)} == {"cancelled"}
    with Session(bind=connection) as s:
        ids = [i.facebook_post_id for i in items_of(connection, sid) if i.facebook_post_id]
        assert {s.get(FacebookPost, i).status for i in ids} == {"deleted"}
    # the job never brings a cancelled series back
    assert run_tick(owner.app, graph)["series"]["scheduled"] == 0


def test_repeat_runs_the_compliance_rules_on_every_post(synced, graph, connection):
    owner, page_id = synced
    calls = len(graph.calls)
    r = fb_series(owner, page_id, first=tomorrow_ist(), repeat={"frequency": "daily", "count": 3}, message="Guaranteed income every month!")
    assert r.status_code == 422 and "compliance" in r.json()["error"]["message"]
    assert len(graph.calls) == calls  # nothing reached Meta

    # a per-date text that breaks a rule fails that date only, when the job makes it
    r = fb_series(owner, page_id, first=tomorrow_ist(), repeat={"frequency": "daily", "count": 40})
    sid = r.json()["id"]
    pending = [i for i in r.json()["items"] if i["status"] == "pending"]
    bad = owner.patch(api(f"/publishing/calendar/items/{pending[0]['id']}"), json={"message": "No risk, guaranteed income"})
    assert bad.status_code == 422
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(PostSeriesItem).where(PostSeriesItem.id == pending[0]["id"])
                  .values(message="No risk at all, join now", scheduled_at=utcnow() + timedelta(days=3)))
        s.commit()
    run_tick(owner.app, graph)
    item = next(i for i in items_of(connection, sid) if i.id == pending[0]["id"])
    assert item.status == "failed" and item.error_code == "compliance_blocked"


def test_a_repeat_needs_the_publish_permission_and_a_future_first_date(synced, viewer, graph):
    owner, page_id = synced
    r = fb_series(viewer, page_id, first=tomorrow_ist(), repeat={"frequency": "daily", "count": 3})
    assert r.status_code == 403
    soon = utcnow() + timedelta(minutes=3)
    r = fb_series(owner, page_id, first=soon, repeat={"frequency": "daily", "count": 3})
    assert r.status_code == 422 and "minutes from now" in r.json()["error"]["message"]
    cal = viewer.get(api("/publishing/calendar"), params={"from": (utcnow() - timedelta(days=10)).isoformat(),
                                                          "to": (utcnow() + timedelta(days=10)).isoformat()})
    assert cal.status_code == 200
    body = cal.json()
    assert not body["canPublishFacebook"] and body["items"] and not any(i["editable"] or i["reschedulable"] for i in body["items"])


# ------------------------------------------------------------------------------------------------ edit / reschedule
def test_reschedule_a_nadia_post_and_lock_external_posts_and_videos(synced, graph, connection):
    owner, page_id = synced
    when = utcnow() + timedelta(days=2)
    made = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Later", "scheduledAt": when.isoformat()})
    post_id, fb_post_id = made.json()["id"], made.json()["fbPostId"]
    new_time = (utcnow() + timedelta(days=4)).replace(microsecond=0)
    r = owner.patch(api(f"/publishing/calendar/items/{post_id}"), json={"scheduledAt": new_time.isoformat(), "message": "Moved"})
    assert r.status_code == 200, r.text
    f = form(graph.last(f"/{fb_post_id}"))
    assert f == {"scheduled_publish_time": [str(int(new_time.timestamp()))], "message": ["Moved"]}
    with Session(bind=connection) as s:
        post = s.get(FacebookPost, post_id)
        assert post.scheduled_publish_time == new_time and post.message == "Moved"

    # outside Meta's window / too soon
    assert owner.patch(api(f"/publishing/calendar/items/{post_id}"), json={"scheduledAt": (utcnow() + timedelta(days=40)).isoformat()}).status_code == 422

    # a post scheduled outside NADIA (synced "Coming soon") is read-only
    with Session(bind=connection) as s:
        external = s.scalar(select(FacebookPost).where(FacebookPost.fb_post_id == f"{PAGE_ID}_3"))
    r = owner.patch(api(f"/publishing/calendar/items/{external.id}"), json={"scheduledAt": new_time.isoformat()})
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "external"

    # a scheduled video cannot be moved (Meta documents no update for it)
    video = owner.put(api("/facebook/videos"), content=MP4, headers={"content-type": "video/mp4"}).json()
    v = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Watch", "videoAssetId": video["id"], "scheduledAt": when.isoformat()})
    assert v.status_code == 201, v.text
    r = owner.patch(api(f"/publishing/calendar/items/{v.json()['id']}"), json={"scheduledAt": new_time.isoformat()})
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "video"
    cal = owner.get(api("/publishing/calendar"), params={"from": utcnow().isoformat(), "to": (utcnow() + timedelta(days=10)).isoformat()}).json()
    row = next(i for i in cal["items"] if i["ref"] == v.json()["id"])
    assert row["mediaKind"] == "video" and not row["reschedulable"] and "video" in row["lockedReason"]


def test_cancel_one_scheduled_post_from_the_calendar(synced, graph, connection):
    owner, page_id = synced
    made = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Later", "scheduledAt": (utcnow() + timedelta(days=2)).isoformat()})
    r = owner.post(api(f"/publishing/calendar/items/{made.json()['id']}/cancel"))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert graph.last(f"/{made.json()['fbPostId']}", "DELETE")


# ------------------------------------------------------------------------------------------------ video / multi-photo
def test_multi_photo_posts_upload_unpublished_photos_then_attach_them(synced, graph):
    owner, page_id = synced
    ids = [owner.put(api("/facebook/assets"), content=JPEG, headers={"content-type": "image/jpeg"}).json()["id"] for _ in range(2)]
    now_post = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Two photos", "photoAssetIds": ids})
    assert now_post.status_code == 201, now_post.text
    uploads = [c for c in graph.calls if c.url.path.endswith(f"{PAGE_ID}/photos")]
    assert len(uploads) == 2 and all(b'name="published"\r\n\r\nfalse' in c.content for c in uploads)
    assert all(b'name="temporary"' not in c.content for c in uploads)
    f = form(graph.last(f"{PAGE_ID}/feed"))
    assert f["message"] == ["Two photos"] and json.loads(f["attached_media[0]"][0]) == {"media_fbid": "photo-1"}
    assert json.loads(f["attached_media[1]"][0]) == {"media_fbid": "photo-1"} and "unpublished_content_type" not in f

    when = utcnow() + timedelta(days=1)
    later = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Later", "photoAssetIds": ids, "scheduledAt": when.isoformat()})
    assert later.status_code == 201
    assert b'name="temporary"\r\n\r\ntrue' in graph.last(f"{PAGE_ID}/photos").content
    f = form(graph.last(f"{PAGE_ID}/feed"))
    assert f["unpublished_content_type"] == ["SCHEDULED"] and f["published"] == ["false"]

    for payload, message in [({"photoAssetIds": ids[:1]}, "2 to 10"), ({"photoAssetIds": ids, "link": "https://eko.example"}, "not a mix")]:
        r = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "x", **payload})
        assert r.status_code == 422 and message in r.json()["error"]["message"]


def test_video_posts_go_to_the_video_host_with_thumbnail_and_schedule(synced, graph, connection, fb_client_as):
    owner, page_id = synced
    bad = owner.put(api("/facebook/videos"), content=b"not a video at all", headers={"content-type": "video/mp4"})
    assert bad.status_code == 422 and "MP4" in bad.json()["error"]["message"]
    video = owner.put(api("/facebook/videos"), content=MP4, headers={"content-type": "video/mp4"})
    assert video.status_code == 201, video.text
    thumb = owner.put(api("/facebook/assets"), content=JPEG, headers={"content-type": "image/jpeg"}).json()["id"]
    when = (utcnow() + timedelta(days=3)).replace(microsecond=0)
    r = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Watch how a CSP works", "videoAssetId": video.json()["id"],
                                                                  "thumbnailAssetId": thumb, "title": "A day at a kiosk",
                                                                  "scheduledAt": when.isoformat()})
    assert r.status_code == 201, r.text
    assert r.json()["fbPostId"] == "video-77" and r.json()["mediaKind"] == "video" and r.json()["status"] == "scheduled"
    call = graph.last(f"{PAGE_ID}/videos")
    assert call.url.host == "graph-video.facebook.com"
    content = call.content
    for name, value in [("description", b"Watch how a CSP works"), ("title", b"A day at a kiosk"), ("published", b"false"),
                        ("scheduled_publish_time", str(int(when.timestamp())).encode())]:
        assert f'name="{name}"\r\n\r\n'.encode() + value in content
    assert MP4 in content and JPEG in content and b'name="message"' not in content

    # the sync never marks the video deleted (its id is not a feed post id); the job then removes the stored bytes
    run_sync(owner.app, page_by_meta_id(connection).id)
    with Session(bind=connection) as s:
        assert s.scalar(select(FacebookPost).where(FacebookPost.fb_post_id == "video-77")).status == "scheduled"
    assert run_tick(owner.app, graph)["videosReleased"] == 1
    with Session(bind=connection) as s:
        asset = s.get(FacebookVideoAsset, video.json()["id"])
        assert asset.released_at is not None and asset.data is None

    small = fb_client_as("usr-mansi", facebook_video_max_mb=1)
    too_big = small.put(api("/facebook/videos"), content=MP4 + b"\x00" * (1024 * 1024), headers={"content-type": "video/mp4"})
    assert too_big.status_code == 413


# ------------------------------------------------------------------------------------------------ first comment
def _comment_calls(graph) -> list[httpx.Request]:
    return [c for c in graph.calls if c.method == "POST" and c.url.path.endswith("/comments")]


def test_first_comment_is_added_as_the_page_with_the_tracked_link(synced, graph, connection):
    owner, page_id = synced
    r = owner.post(api(f"/facebook/pages/{page_id}/posts"),
                   json={"message": "Hello", "firstComment": {"enabled": True, "text": "Start your Eko Kiosk: {link}"}})
    assert r.status_code == 201, r.text
    assert r.json()["firstCommentWarning"] is None
    calls = _comment_calls(graph)
    assert len(calls) == 1 and calls[0].url.path.endswith(f"/{r.json()['fbPostId']}/comments")
    message = form(calls[0])["message"][0]
    link = message.split(": ", 1)[1]
    assert message.startswith("Start your Eko Kiosk: https://kiosk.eko.in/?")
    assert dict(parse_qsl(urlparse(link).query)) == {"utm_source": "facebook", "utm_medium": "organic", "utm_campaign": "nadia_post",
                                                    "utm_content": r.json()["id"], "placement": "facebook_organic"}
    with Session(bind=connection) as s:
        row = s.scalar(select(PostFirstComment).where(PostFirstComment.facebook_post_id == r.json()["id"]))
        assert row.status == "posted" and row.comment_id
        assert s.scalar(select(ActivityEvent).where(ActivityEvent.title == "Facebook Website Link Comment Added")) is not None

    # a comment that breaks a compliance rule stops the post before Meta is called
    before = len(graph.calls)
    bad = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Hi", "firstComment": {"enabled": True, "text": "Guaranteed income {link}"}})
    assert bad.status_code == 422 and len(graph.calls) == before


def test_first_comment_without_the_permission_warns_and_never_fails_the_post(synced, graph, connection):
    owner, page_id = synced
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        page = s.get(FacebookPage, page_id)
        page.granted_scopes = [p for p in page.granted_scopes if p != "pages_manage_engagement"]
        s.commit()
    r = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Hello", "firstComment": {"enabled": True}})
    assert r.status_code == 201 and r.json()["firstCommentWarning"] == FB_MISSING
    assert _comment_calls(graph) == []
    with Session(bind=connection) as s:
        row = s.scalar(select(PostFirstComment).where(PostFirstComment.facebook_post_id == r.json()["id"]))
        assert row.status == "skipped" and row.error_code == "missing_permission"

    # Meta refusing the comment (permission removed later) is a skip too, not a failure of the post
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.get(FacebookPage, page_id).granted_scopes = [*s.get(FacebookPage, page_id).granted_scopes, "pages_manage_engagement"]
        s.commit()
    graph.fail["/comments"] = [FakeGraph.error(200, 403)]
    r = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Again", "firstComment": {"enabled": True}})
    assert r.status_code == 201 and r.json()["firstCommentWarning"] == FB_MISSING


def test_scheduled_posts_get_their_comment_when_they_go_live(synced, graph, connection):
    owner, page_id = synced
    r = fb_series(owner, page_id, first=tomorrow_ist(), repeat={"frequency": "daily", "count": 2}, first_comment={"enabled": True})
    assert r.status_code == 201, r.text
    first = r.json()["items"][0]
    assert _comment_calls(graph) == []
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        post = s.get(FacebookPost, first["postRef"])
        fb_post_id = post.fb_post_id
        post.scheduled_publish_time = utcnow() - timedelta(minutes=1)
        s.execute(update(PostFirstComment).where(PostFirstComment.facebook_post_id == post.id).values(due_at=utcnow() - timedelta(minutes=1)))
        s.commit()
    assert run_tick(owner.app, graph)["firstComments"] == {"posted": 0, "skipped": 0, "failed": 0, "waiting": 1}  # not live yet
    graph.live.add(fb_post_id)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(PostFirstComment).values(due_at=utcnow() - timedelta(minutes=1)).where(PostFirstComment.status == "pending",
                                                                                               PostFirstComment.facebook_post_id == first["postRef"]))
        s.commit()
    assert run_tick(owner.app, graph)["firstComments"]["posted"] == 1
    assert _comment_calls(graph)[-1].url.path.endswith(f"/{fb_post_id}/comments")
    with Session(bind=connection) as s:
        assert s.get(FacebookPost, first["postRef"]).status == "published"


def test_the_content_scheduler_setting_adds_the_comment_to_agent_posts():
    from app.agents.content_scheduler import DEFAULT_SETTINGS

    setting = DEFAULT_SETTINGS["firstComment"]
    assert setting["enabled"] is True and "{link}" in setting["text"]


# ------------------------------------------------------------------------------------------------ attribution
def test_organic_post_signups_are_facebook_or_instagram_and_never_paid():
    from app.services import lead_attribution as la
    from app.services.ads import platform_split as ps

    fb = la.for_signup(utm_source="facebook", utm_medium="organic", utm_campaign="nadia_post", attribution_tier=None,
                       extra={"utm_content": "fbpo_1", "placement": "facebook_organic"})
    ig = la.for_signup(utm_source="instagram", utm_medium="organic", utm_campaign="nadia_post", attribution_tier=None,
                       extra={"utm_content": "igp_1", "placement": "instagram_organic"})
    assert (fb.certainty, fb.tab, fb.meta_ad, fb.chip) == ("organic", "facebook", False, "Facebook · organic post")
    assert (ig.certainty, ig.tab, ig.meta_ad, ig.chip) == ("organic", "instagram", False, "Instagram · organic post")
    # never counted as ad sign-ups in the spend split
    for medium, placement in [("organic", "facebook_organic"), ("organic", "instagram_organic"), ("organic", None)]:
        assert ps.signup_ref(utm_source="instagram", utm_campaign="nadia_post", matched_campaign_id=None, attribution_tier=None,
                             extra={"placement": placement}, utm_medium=medium) is None
    # the paid rule is unchanged: utm_source=fb alone says nothing about the platform
    paid = ps.signup_ref(utm_source="fb", utm_campaign="123456789", matched_campaign_id="123456789", attribution_tier="campaign_matched",
                         extra={}, utm_medium="paid")
    assert paid is not None and paid.platform is None
    assert ps.signup_ref(utm_source="fb", utm_campaign="1", matched_campaign_id=None, attribution_tier=None,
                         extra={"placement": "Instagram_Stories"}, utm_medium="paid").platform == "instagram"
    # the tab counts still reconcile: all = facebook + instagram + kiosk_other
    counts = la.breakdown([("kiosk", fb), ("kiosk", ig), ("kiosk", la.for_signup(utm_source="google", utm_medium="cpc", utm_campaign="x",
                                                                                 attribution_tier=None))])
    assert counts["facebook_organic"] == 1 and counts["instagram_organic"] == 1
    assert counts["kiosk_meta"] == 2 and counts["kiosk_other"] == 1


def test_calendar_shows_organic_signups_per_published_post(synced, graph, connection):
    from app.models import AdsWebsiteSignup

    owner, page_id = synced
    r = owner.post(api(f"/facebook/pages/{page_id}/posts"), json={"message": "Hello"})
    post_id = r.json()["id"]
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        cols = {c.name for c in AdsWebsiteSignup.__table__.columns}
        for n, placement in enumerate(["facebook_organic", "facebook_organic", "Facebook_Mobile_Feed"]):
            values = dict(workspace_id=DEV_WORKSPACE, signup_id=f"sg-cal-{n}", utm_source="facebook", utm_medium="organic",
                          utm_campaign="nadia_post", extra={"utm_content": post_id, "placement": placement})
            s.add(AdsWebsiteSignup(**{k: v for k, v in values.items() if k in cols}))
        s.commit()
    cal = owner.get(api("/publishing/calendar"), params={"from": (utcnow() - timedelta(days=1)).isoformat(),
                                                         "to": (utcnow() + timedelta(days=1)).isoformat()}).json()
    assert next(i for i in cal["items"] if i["ref"] == post_id)["organicSignups"] == 2


def test_calendar_range_is_bounded(owner):
    r = owner.get(api("/publishing/calendar"), params={"from": "2026-01-01T00:00:00+00:00", "to": "2026-12-01T00:00:00+00:00"})
    assert r.status_code == 422
