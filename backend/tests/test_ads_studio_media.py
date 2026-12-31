"""Video and carousel ads: format rules, chunked video storage, the Meta video upload (simple and resumable) with the
processing wait, carousel payloads, "Preview on Meta" (generatepreviews) and reuse of the uploaded media at publish.
Meta is always simulated (httpx.MockTransport); files are tiny synthetic MP4s, never real videos."""

from __future__ import annotations

import struct
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ActivityEvent, AdsStudioDraft, AdsStudioMedia, AdsStudioMediaChunk
from app.services.ads import write_policy
from app.services.ads.studio import formats
from app.services.ads.studio import media as media_store
from app.services.ads.studio.meta import MetaConfig, MetaPublishError, MetaStudioClient

from .conftest import api
from .test_ads_studio_api import LIVE, declare, make_draft, reference, studio, writes  # noqa: F401 - fixtures
from .test_ads_studio_multi_ad import AD_SET, AdSetMeta, copy_in, ready_existing, set_control, synced  # noqa: F401 - synced is a fixture
from .test_ads_studio_rules import JPEG, PNG, TOKEN, FakeMeta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

PREVIEW_SRC = "https://www.facebook.com/ads/api/preview_iframe.php?d=abc&amp;t=1"


def mp4(size: int = 4096, seconds: int = 6, brand: bytes = b"isom") -> bytes:
    """A synthetic ISO media file: ftyp, moov/mvhd (timescale 1000, ``seconds`` long) and mdat padding to ``size``."""
    ftyp = struct.pack(">I4s4sI4s", 20, b"ftyp", brand, 0, b"mp41")
    mvhd_body = bytes(4) + struct.pack(">IIII", 0, 0, 1000, seconds * 1000) + bytes(80)
    mvhd = struct.pack(">I4s", 8 + len(mvhd_body), b"mvhd") + mvhd_body
    moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
    head = ftyp + moov
    return head + struct.pack(">I4s", size - len(head), b"mdat") + bytes(size - len(head) - 8)


class MediaMeta(FakeMeta):
    """FakeMeta plus advideos (simple and resumable), video status and generatepreviews."""

    def __init__(self, *, statuses: list[str] | None = None, preview_body: str | None = None, **kw):
        super().__init__(**kw)
        self.video_statuses = list(statuses or ["ready"])
        self.preview_body = preview_body if preview_body is not None else f'<iframe src="{PREVIEW_SRC}" width="320"></iframe>'
        self.transfers: list[int] = []
        self.uploaded_bytes = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split("/", 2)[2]
        if path.endswith("advideos"):
            self.requests.append((request.method, path, None, request))
            content = request.read()
            fields = self.fields(request, content)
            phase = fields.get("upload_phase")
            if phase == "start":
                return httpx.Response(200, json={"upload_session_id": "sess_1", "video_id": "vid_big", "start_offset": "0", "end_offset": "1024"})
            if phase == "transfer":
                offset = int(fields["start_offset"])
                self.transfers.append(offset)
                nxt = offset + 1024
                total = getattr(self, "total", 0)
                return httpx.Response(200, json={"start_offset": str(min(nxt, total)), "end_offset": str(min(nxt + 1024, total))})
            if phase == "finish":
                return httpx.Response(200, json={"success": True})
            self.uploaded_bytes += len(content)
            return httpx.Response(200, json={"id": "vid_1"})
        if path.endswith("generatepreviews"):
            self.requests.append((request.method, path, None, request))
            return httpx.Response(200, json={"data": [{"body": self.preview_body}]})
        if request.method == "GET" and path.startswith("vid_"):
            self.requests.append((request.method, path, None, request))
            state = self.video_statuses.pop(0) if len(self.video_statuses) > 1 else self.video_statuses[0]
            return httpx.Response(200, json={"id": path, "status": {"video_status": state, "processing_progress": 100}})
        return super().handle(request)


def _fields(request: httpx.Request, content: bytes) -> dict[str, str]:
    """Form fields of a urlencoded or multipart body (file parts skipped)."""
    ctype = request.headers.get("content-type", "")
    if ctype.startswith("application/x-www-form-urlencoded"):
        return {k: v[0] for k, v in parse_qs(content.decode()).items()}
    out: dict[str, str] = {}
    for part in content.split(b"--" + ctype.split("boundary=")[-1].encode()):
        head, _, body = part.partition(b"\r\n\r\n")
        if b"filename=" in head or b'name="' not in head:
            continue
        out[head.split(b'name="')[1].split(b'"')[0].decode()] = body.rstrip(b"\r\n").decode(errors="replace")
    return out


MediaMeta.fields = staticmethod(_fields)


def _client(meta: FakeMeta) -> MetaStudioClient:
    return MetaStudioClient(MetaConfig(token=TOKEN, api_version="v26.0", account_id="act_42", page_id="page_1"), transport=meta.transport)


# ------------------------------------------------------------------------------------------------ format rules
def _cards(n: int, **over) -> list[dict]:
    return [{"key": f"card{i}", "headline": f"Card {i} headline", "description": "Short words", **over} for i in range(n)]


def test_format_normalize_accepts_image_video_and_carousel():
    assert formats.normalize({}) == {"format": "image"}
    assert formats.normalize({"format": "video"}) == {"format": "video"}
    out = formats.normalize({"format": "carousel", "cards": _cards(3), "multi_share_optimized": False, "end_card": False})
    assert out["format"] == "carousel" and [c["key"] for c in out["cards"]] == ["card0", "card1", "card2"]
    assert out["multi_share_optimized"] is False and out["end_card"] is False


@pytest.mark.parametrize("raw, words", [
    ({"format": "carousel", "cards": _cards(1)}, "2 to 10"),
    ({"format": "carousel", "cards": _cards(11)}, "2 to 10"),
    ({"format": "carousel", "cards": _cards(6), "multi_share_optimized": False}, "Let Meta order"),
    ({"format": "carousel", "cards": _cards(2, headline=" ")}, "needs a headline"),
    ({"format": "carousel", "cards": _cards(2, headline="x" * 121)}, "longer than 120"),
    ({"format": "carousel", "cards": _cards(2, description="x" * 201)}, "longer than 200"),
    ({"format": "carousel", "cards": [{"key": "dup1", "headline": "a"}, {"key": "dup1", "headline": "b"}]}, "no valid id"),
    ({"format": "gif"}, "single image"),
])
def test_format_normalize_refuses_what_meta_refuses(raw, words):
    with pytest.raises(formats.FormatError, match=words):
        formats.normalize(raw)


def test_banned_words_are_checked_on_every_card():
    copy = formats.normalize({"format": "carousel", "cards": [{"key": "aaaa", "headline": "Check Eligibility now"},
                                                              {"key": "bbbb", "headline": "Fine", "description": "Guaranteed income"}]})
    found = formats.violations(copy)
    assert found and any("Eligibility" in str(v) for v in found)


def test_missing_media_lists_each_ads_needs_in_plain_words():
    video = {"format": "video"}
    carousel = {"format": "carousel", "cards": [{"key": "aaaa"}, {"key": "bbbb"}]}
    out = formats.missing([(1, video), (2, carousel)], {(1, "video"), (2, "card-aaaa"), (2, "card-bbbb-video")},
                          ad1_image=False, extra_images=set(), platform="both")
    assert out == ["Ad 1: choose a thumbnail for the video.", "Ad 2: card 2 needs a picture.",
                   "Ad 2: card 2 has a video, which Meta does not support on Instagram. Remove it or run on Facebook only."]
    assert formats.missing([(1, video)], {(1, "video"), (1, "thumbnail")}, ad1_image=False, extra_images=set(), platform="both") == []


def test_video_checks_read_the_signature_and_length():
    data = mp4(4096, seconds=6)
    assert media_store.sniff_video(data[:16]) == "video/mp4"
    assert media_store.sniff_video(mp4(4096, brand=b"qt  ")[:16]) == "video/quicktime"
    assert media_store.sniff_video(b"\x89PNG\r\n\x1a\n" + bytes(8)) is None
    assert media_store.parse_duration_ms(lambda o, n: data[o:o + n], len(data)) == 6000


# ------------------------------------------------------------------------------------------------ Meta client
def test_small_video_upload_is_one_request_then_waits_until_ready(provider_write_scope):
    meta = MediaMeta(statuses=["processing", "processing", "ready"])
    data = mp4(4096)
    slept: list[float] = []
    with _client(meta) as client:
        vid = client.upload_video(size=len(data), read=lambda o, n: data[o:o + n], content_type="video/mp4", chunk_bytes=8192)
        client.wait_video_ready(vid, timeout=30, sleep=slept.append, poll=3)
    assert vid == "vid_1" and slept == [3, 3]
    assert [r[1] for r in meta.requests] == ["act_42/advideos", "vid_1", "vid_1", "vid_1"]
    upload = meta.requests[0][3]
    assert b'name="source"' in upload.content and TOKEN not in str(upload.url)


def test_large_video_upload_uses_the_resumable_phases(provider_write_scope):
    meta = MediaMeta()
    data = mp4(3000)
    meta.total = len(data)
    with _client(meta) as client:
        vid = client.upload_video(size=len(data), read=lambda o, n: data[o:o + n], content_type="video/mp4", chunk_bytes=1024)
    assert vid == "vid_big" and meta.transfers == [0, 1024, 2048]
    phases = [_fields(r[3], r[3].content).get("upload_phase") for r in meta.requests]
    assert phases == ["start", "transfer", "transfer", "transfer", "finish"]


def test_video_processing_error_and_timeout_stop_with_plain_words(provider_write_scope):
    with _client(MediaMeta(statuses=["error"])) as client, pytest.raises(MetaPublishError, match="could not process"):
        client.wait_video_ready("vid_1", timeout=10, sleep=lambda s: None)
    with _client(MediaMeta(statuses=["processing"])) as client, pytest.raises(MetaPublishError, match="still processing"):
        client.wait_video_ready("vid_1", timeout=6, sleep=lambda s: None, poll=3)


def test_upload_media_is_a_write_policy_action():
    assert "upload_media" in write_policy.ACTIONS and "upload_media" not in write_policy.FULL


# ------------------------------------------------------------------------------------------------ API helpers
def upload_video(client, draft_id: str, data: bytes, position: int = 1, slot: str = "video", content_type: str = "video/mp4"):
    r = client.post(api(f"/ads/studio/drafts/{draft_id}/media/{position}/{slot}/video"), json={"contentType": content_type, "size": len(data)})
    assert r.status_code == 201, r.text
    row = r.json()
    step = row["chunkBytes"]
    for seq, start in enumerate(range(0, len(data), step)):
        c = client.put(api(f"/ads/studio/drafts/{draft_id}/media/{row['id']}/chunk"), params={"seq": seq}, content=data[start:start + step],
                       headers={"content-type": "application/octet-stream"})
        assert c.status_code == 200, c.text
    return client.post(api(f"/ads/studio/drafts/{draft_id}/media/{row['id']}/complete"))


def set_format(client, draft_id: str, fmt: str, position: int = 1, **extra):
    return client.put(api(f"/ads/studio/drafts/{draft_id}/format"), json={"position": position, "format": fmt, **extra})


def video_draft(client) -> dict:
    d = make_draft(client)
    assert set_format(client, d["id"], "video").status_code == 200
    done = upload_video(client, d["id"], mp4(4096))
    assert done.status_code == 200, done.text
    r = client.put(api(f"/ads/studio/drafts/{d['id']}/media/1/thumbnail/image"), content=JPEG, headers={"content-type": "image/jpeg"})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------------------------------------ video ads
def test_video_draft_stores_parts_and_publishes_a_video_creative(studio, connection, live_dev_workspace, monkeypatch):
    monkeypatch.setattr(media_store, "CHUNK_BYTES", 1024)  # several small parts instead of 8 MB ones
    meta = MediaMeta()
    meta.total = 3000  # bigger than one part: sent to Meta with the resumable phases
    owner = studio(meta=meta, **LIVE)
    d = make_draft(owner)
    out = set_format(owner, d["id"], "video").json()
    assert out["copy"]["format"] == "video" and out["mediaMissing"] == ["The ad: upload the video.", "The ad: choose a thumbnail for the video."]
    assert out["canPublish"] is False
    assert upload_video(owner, d["id"], mp4(3000)).status_code == 200
    with Session(bind=connection) as s:
        row = s.scalar(select(AdsStudioMedia).where(AdsStudioMedia.draft_id == d["id"]))
        assert row.status == "ready" and row.duration_ms == 6000 and row.size_bytes == 3000
        assert s.scalar(select(func.count()).select_from(AdsStudioMediaChunk).where(AdsStudioMediaChunk.media_id == row.id)) == 3
    got = owner.get(api(f"/ads/studio/drafts/{d['id']}/media/{row.id}"), headers={"Range": "bytes=0-15"})
    assert got.status_code == 206 and got.content == mp4(3000)[:16] and got.headers["content-range"] == "bytes 0-15/3000"
    thumb = owner.put(api(f"/ads/studio/drafts/{d['id']}/media/1/thumbnail/image"), content=JPEG, headers={"content-type": "image/jpeg"}).json()
    assert thumb["mediaMissing"] == [] and {m["slot"] for m in thumb["media"]} == {"video", "thumbnail"}
    assert declare(owner, d["id"])["canPublish"] is True

    r = owner.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "live" and r.json()["error"] is None
    paths = [x[1] for x in meta.requests if x[0] == "POST"]
    assert paths.index("act_42/advideos") < paths.index("act_42/campaigns")  # media first: a failure creates nothing
    creative = next(x[2] for x in meta.requests if x[1] == "act_42/adcreatives")
    video = creative["object_story_spec"]["video_data"]
    assert meta.transfers == [0, 1024, 2048]
    assert video["video_id"] == "vid_big" and video["image_hash"] == "hash123" and "link_data" not in creative["object_story_spec"]
    assert video["call_to_action"]["value"]["link"].startswith("https://")


def test_video_still_processing_creates_nothing_and_keeps_the_draft(studio, connection, live_dev_workspace, monkeypatch):
    monkeypatch.setattr(media_store, "VIDEO_READY_TIMEOUT", 0)
    meta = MediaMeta(statuses=["processing"])
    owner = studio(meta=meta, **LIVE)
    d = video_draft(owner)
    declare(owner, d["id"])
    r = owner.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 502 or r.status_code >= 400, r.text
    assert "still processing" in r.text
    assert not any(x[1].endswith(("campaigns", "adsets", "ads", "adcreatives")) for x in writes(meta))
    with Session(bind=connection) as s:
        draft = s.get(AdsStudioDraft, d["id"])
        assert draft.mode == "dry_run" and draft.result["meta_media"]["42"]["1:video"]["ref"] == "vid_1"
    meta.video_statuses = ["ready"]
    again = owner.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert again.status_code == 200, again.text
    assert sum(1 for x in writes(meta) if x[1] == "act_42/advideos") == 1  # the video was not sent twice


def test_video_upload_validation(studio, live_dev_workspace):
    owner = studio(**LIVE)
    d = make_draft(owner)
    url = api(f"/ads/studio/drafts/{d['id']}/media/1/video/video")
    # The slot must match the ad's format.
    assert owner.post(url, json={"contentType": "video/mp4", "size": 4096}).status_code == 422
    set_format(owner, d["id"], "video")
    assert owner.post(url, json={"contentType": "video/webm", "size": 4096}).status_code == 422
    assert owner.post(url, json={"contentType": "video/mp4", "size": media_store.MAX_VIDEO_BYTES + 1}).status_code == 422
    assert owner.post(url, json={"contentType": "video/mp4", "size": 10}).status_code == 422
    row = owner.post(url, json={"contentType": "video/mp4", "size": 4096}).json()
    chunk = api(f"/ads/studio/drafts/{d['id']}/media/{row['id']}/chunk")
    assert owner.put(chunk, params={"seq": 1}, content=b"x" * 10).status_code == 422  # out of order
    assert owner.put(chunk, params={"seq": 0}, content=b"x" * 10).status_code == 422  # wrong size
    assert owner.post(api(f"/ads/studio/drafts/{d['id']}/media/{row['id']}/complete")).status_code == 422  # parts missing
    # Not a video: refused and removed.
    bad = upload_video(owner, d["id"], b"\x89PNG\r\n\x1a\n" + bytes(4088))
    assert bad.status_code == 422 and "not an MP4" in bad.text
    assert all(m["slot"] != "video" for m in owner.get(api(f"/ads/studio/drafts/{d['id']}")).json()["media"])
    too_short = upload_video(owner, d["id"], mp4(4096, seconds=0))
    assert too_short.status_code == 422 and "1 second" in too_short.text
    # Thumbnails are pictures, checked by their bytes.
    assert owner.put(api(f"/ads/studio/drafts/{d['id']}/media/1/thumbnail/image"), content=mp4(4096),
                     headers={"content-type": "image/jpeg"}).status_code == 422


def test_viewers_and_editors_without_ads_manage(studio, viewer_client, live_dev_workspace):
    owner = studio(**LIVE)
    d = video_draft(owner)
    assert viewer_client.put(api(f"/ads/studio/drafts/{d['id']}/format"), json={"format": "image"}).status_code == 403
    assert viewer_client.post(api(f"/ads/studio/drafts/{d['id']}/media/1/video/video"), json={"contentType": "video/mp4", "size": 4096}).status_code == 403
    assert viewer_client.post(api(f"/ads/studio/drafts/{d['id']}/meta-preview")).status_code == 403
    editor = studio("usr-ananya", **LIVE)
    assert editor.post(api(f"/ads/studio/drafts/{d['id']}/meta-preview")).status_code == 403


# ------------------------------------------------------------------------------------------------ carousel ads
def test_carousel_publishes_child_attachments_with_each_cards_picture(studio, live_dev_workspace):
    meta = MediaMeta()
    owner = studio(meta=meta, **LIVE)
    d = make_draft(owner)
    cards = [{"key": "aaaa", "headline": "Open a kiosk", "description": "In your village"},
             {"key": "bbbb", "headline": "Serve your village", "link": "kiosk.eko.in/apply"},
             {"key": "cccc", "headline": "Earn every month"}]
    r = set_format(owner, d["id"], "carousel", cards=cards, multiShareOptimized=False, endCard=False)
    assert r.status_code == 200, r.text
    assert len(r.json()["mediaMissing"]) == 3 and [c["key"] for c in r.json()["copy"]["cards"]] == ["aaaa", "bbbb", "cccc"]
    for key, pic in (("aaaa", PNG), ("bbbb", JPEG), ("cccc", PNG)):
        ctype = "image/png" if pic is PNG else "image/jpeg"
        assert owner.put(api(f"/ads/studio/drafts/{d['id']}/media/1/card-{key}/image"), content=pic, headers={"content-type": ctype}).status_code == 200
    # A card video is Facebook only.
    vid = upload_video(owner, d["id"], mp4(4096), slot="card-aaaa-video").json()
    assert any("Instagram" in m for m in vid["mediaMissing"]) and vid["canPublish"] is False
    media_id = next(m["id"] for m in vid["media"] if m["slot"] == "card-aaaa-video")
    assert owner.delete(api(f"/ads/studio/drafts/{d['id']}/media/{media_id}")).json()["mediaMissing"] == []
    declare(owner, d["id"])
    pub = owner.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert pub.status_code == 200, pub.text
    creative = next(x[2] for x in meta.requests if x[1] == "act_42/adcreatives")
    link_data = creative["object_story_spec"]["link_data"]
    assert [c["name"] for c in link_data["child_attachments"]] == ["Open a kiosk", "Serve your village", "Earn every month"]
    assert all(c["image_hash"] == "hash123" and "video_id" not in c for c in link_data["child_attachments"])
    assert link_data["child_attachments"][1]["link"] == "https://kiosk.eko.in/apply"
    assert link_data["multi_share_optimized"] is False and link_data["multi_share_end_card"] is False
    assert sum(1 for x in writes(meta) if x[1] == "act_42/adimages") == 3


def test_carousel_card_text_breaking_the_rules_is_refused(studio, live_dev_workspace):
    owner = studio(**LIVE)
    d = make_draft(owner)
    r = set_format(owner, d["id"], "carousel", cards=[{"key": "aaaa", "headline": "Check Eligibility"}, {"key": "bbbb", "headline": "Fine"}])
    assert r.status_code == 422 and r.json()["error"]["details"]["violations"]
    assert set_format(owner, d["id"], "carousel", cards=[{"key": "aaaa", "headline": "One card"}]).status_code == 422
    # Removing a card removes its picture.
    set_format(owner, d["id"], "carousel", cards=[{"key": "aaaa", "headline": "A"}, {"key": "bbbb", "headline": "B"}])
    owner.put(api(f"/ads/studio/drafts/{d['id']}/media/1/card-bbbb/image"), content=PNG, headers={"content-type": "image/png"})
    out = set_format(owner, d["id"], "carousel", cards=[{"key": "aaaa", "headline": "A"}, {"key": "cccc", "headline": "C"}]).json()
    assert out["media"] == []


# ------------------------------------------------------------------------------------------------ Preview on Meta
def test_preview_on_meta_uploads_once_and_publish_reuses_it(studio, connection, live_dev_workspace):
    meta = MediaMeta()
    owner = studio(meta=meta, **LIVE)
    d = video_draft(owner)
    assert owner.get(api(f"/ads/studio/drafts/{d['id']}")).json()["canPreviewOnMeta"] is True
    r = owner.post(api(f"/ads/studio/drafts/{d['id']}/meta-preview"))
    assert r.status_code == 200, r.text
    out = r.json()
    assert [(p["platform"], p["format"]) for p in out["previews"]] == [("facebook", "feed"), ("instagram", "feed"), ("facebook", "story"),
                                                                      ("instagram", "story"), ("facebook", "reels"), ("instagram", "reels")]
    assert all(p["source"] == "meta" and p["src"] == PREVIEW_SRC.replace("&amp;", "&") for p in out["previews"])
    assert sorted(out["uploaded"]) == ["1:thumbnail", "1:video"] and out["reused"] == []
    calls = [x for x in meta.requests if x[1] == "act_42/generatepreviews"]
    assert [c[3].url.params["ad_format"] for c in calls] == ["MOBILE_FEED_STANDARD", "INSTAGRAM_STANDARD", "FACEBOOK_STORY_MOBILE",
                                                             "INSTAGRAM_STORY", "FACEBOOK_REELS_MOBILE", "INSTAGRAM_REELS"]
    assert '"video_id": "vid_1"' in calls[0][3].url.params["creative"] and "<meta media" not in calls[0][3].url.params["creative"]
    # Nothing but media: no campaign, ad set, creative or ad on Meta, and the draft is still a dry run.
    assert {x[1] for x in writes(meta)} == {"act_42/advideos", "act_42/adimages"}
    with Session(bind=connection) as s:
        assert s.scalar(select(ActivityEvent).where(ActivityEvent.title == "Ad Studio: previewed on Meta")) is not None
        assert s.get(AdsStudioDraft, d["id"]).mode == "dry_run"
    again = owner.post(api(f"/ads/studio/drafts/{d['id']}/meta-preview")).json()
    assert again["uploaded"] == [] and sorted(again["reused"]) == ["1:thumbnail", "1:video"]

    declare(owner, d["id"])
    meta.requests.clear()
    pub = owner.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert pub.status_code == 200, pub.text
    assert not any(x[1] in ("act_42/advideos", "act_42/adimages") for x in writes(meta))  # reused, not sent again
    creative = next(x[2] for x in meta.requests if x[1] == "act_42/adcreatives")
    assert creative["object_story_spec"]["video_data"]["video_id"] == "vid_1"


def test_preview_on_meta_never_returns_an_unsafe_frame(studio, live_dev_workspace):
    meta = MediaMeta(preview_body='<iframe src="https://evil.example/ads/api/preview_iframe.php?x=1"></iframe>')
    owner = studio(meta=meta, **LIVE)
    d = make_draft(owner)
    owner.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    out = owner.post(api(f"/ads/studio/drafts/{d['id']}/meta-preview")).json()
    assert all(p["source"] == "unavailable" and p["src"] is None for p in out["previews"])
    assert out["uploaded"] == ["1:image"]
    # The single picture uploaded for the preview is reused by publish.
    declare(owner, d["id"])
    meta.requests.clear()
    assert owner.post(api(f"/ads/studio/drafts/{d['id']}/publish")).status_code == 200
    assert not any(x[1] == "act_42/adimages" for x in writes(meta))


def test_preview_on_meta_needs_finished_media_and_a_live_workspace(studio, live_dev_workspace):
    owner = studio(**LIVE)
    d = make_draft(owner)
    set_format(owner, d["id"], "video")
    r = owner.post(api(f"/ads/studio/drafts/{d['id']}/meta-preview"))
    assert r.status_code == 422 and r.json()["error"]["details"]["missing"]


def test_preview_on_meta_is_refused_in_a_demo_workspace(studio):
    owner = studio(**LIVE)  # the dev workspace is a demo workspace unless made live
    d = video_draft(owner)
    r = owner.post(api(f"/ads/studio/drafts/{d['id']}/meta-preview"))
    assert r.status_code in (403, 409), r.text


def test_duplicate_copies_the_media(studio, connection, live_dev_workspace):
    owner = studio(**LIVE)
    d = video_draft(owner)
    r = owner.post(api(f"/ads/studio/drafts/{d['id']}/duplicate"), json={})
    assert r.status_code in (200, 201), r.text
    copy = r.json()
    assert {m["slot"] for m in copy["media"]} == {"video", "thumbnail"} and copy["mediaMissing"] == []


# ------------------------------------------------------------------------------------------------ several ads
def test_each_ad_of_a_multi_ad_draft_has_its_own_format(studio, reference, live_dev_workspace):
    meta = MediaMeta()
    owner = studio(meta=meta, **LIVE)
    d = make_draft(owner, extraAds=[copy_in(1), copy_in(2)])
    owner.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    cards = [{"key": "aaaa", "headline": "First card"}, {"key": "bbbb", "headline": "Second card"}]
    out = set_format(owner, d["id"], "carousel", position=2, cards=cards).json()
    assert [a["format"] for a in out["extraAds"]] == ["carousel", "image"] and out["copy"]["format"] == "image"
    assert set_format(owner, d["id"], "video", position=3).status_code == 200
    assert set_format(owner, d["id"], "video", position=4).status_code == 404  # no ad 4
    for key in ("aaaa", "bbbb"):
        owner.put(api(f"/ads/studio/drafts/{d['id']}/media/2/card-{key}/image"), content=JPEG, headers={"content-type": "image/jpeg"})
    assert upload_video(owner, d["id"], mp4(4096), position=3).status_code == 200
    last = owner.put(api(f"/ads/studio/drafts/{d['id']}/media/3/thumbnail/image"), content=JPEG, headers={"content-type": "image/jpeg"}).json()
    assert last["mediaMissing"] == []
    # Editing the extra ads' copy keeps each ad's format.
    kept = owner.put(api(f"/ads/studio/drafts/{d['id']}/ads"), json={"ads": [copy_in(3), copy_in(4)]}).json()
    assert [a["format"] for a in kept["extraAds"]] == ["carousel", "video"] and kept["mediaMissing"] == []
    declare(owner, d["id"])
    pub = owner.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert pub.status_code == 200 and pub.json()["error"] is None, pub.text
    specs = [x[2]["object_story_spec"] for x in meta.requests if x[1] == "act_42/adcreatives"]
    assert specs[0]["link_data"]["image_hash"] == "hash123"
    assert [c["name"] for c in specs[1]["link_data"]["child_attachments"]] == ["First card", "Second card"]
    assert specs[2]["video_data"]["video_id"] == "vid_1"


def test_ads_added_to_an_existing_ad_set_can_be_videos(studio, live_dev_workspace, synced, connection):
    set_control(connection, "full")

    class ExistingMediaMeta(MediaMeta, AdSetMeta):
        pass

    meta = ExistingMediaMeta()
    owner = studio(meta=meta, **LIVE)
    d = ready_existing(owner, ads=(1, 2))
    assert set_format(owner, d["id"], "video", position=2).status_code == 200
    assert owner.get(api(f"/ads/studio/drafts/{d['id']}")).json()["canPublish"] is False
    upload_video(owner, d["id"], mp4(4096), position=2)
    owner.put(api(f"/ads/studio/drafts/{d['id']}/media/2/thumbnail/image"), content=JPEG, headers={"content-type": "image/jpeg"})
    pub = owner.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert pub.status_code == 200 and pub.json()["status"] == "built", pub.text
    sent = [x[1] for x in writes(meta)]
    assert sent.index("act_42/advideos") < sent.index("act_42/adcreatives") and not [p for p in sent if p.endswith(("campaigns", "adsets"))]
    specs = [x[2]["object_story_spec"] for x in meta.requests if x[1] == "act_42/adcreatives"]
    assert specs[1]["video_data"]["video_id"] == "vid_1"
    assert {x[2]["adset_id"] for x in meta.requests if x[1] == "act_42/ads"} == {AD_SET}
