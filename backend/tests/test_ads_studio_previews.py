"""Batch 17 M4 (P1-12): ad previews. Meta is simulated; nothing here reaches real Meta.

Documented contract used: ``GET /{ad_id}/previews?ad_format=…`` returns ``{data: [{body}]}`` with an iframe whose src
is ``https://www.facebook.com/ads/api/preview_iframe.php?…`` (valid 24 hours).
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.services.ads.studio import previews

from .test_ads_safety import posts, published, ready  # noqa: F401
from .test_ads_studio_api import LIVE, api, reference, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import TOKEN, FakeMeta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

GOOD = '<iframe src="https://www.facebook.com/ads/api/preview_iframe.php?d=AQ&amp;t=AQ" width="274" height="213" scrolling="yes" style="border: none;"></iframe>'


class Previewer(FakeMeta):
    def __init__(self, body=GOOD, status=200, **kw):
        super().__init__(**kw)
        self.body, self.status = body, status

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/previews"):
            self.requests.append(("GET", request.url.path.split("/", 2)[2], None, request))
            if self.status != 200:
                return httpx.Response(self.status, json={"error": {"message": f"bad (access_token={TOKEN})", "code": 100}})
            return httpx.Response(200, json={"data": [{"body": self.body}]})
        return super().handle(request)


@pytest.mark.parametrize("body,ok", [
    (GOOD, True),
    ('<iframe src="http://www.facebook.com/ads/api/preview_iframe.php?d=1"></iframe>', False),      # not https
    ('<iframe src="https://evil.example/ads/api/preview_iframe.php?d=1"></iframe>', False),         # other origin
    ('<iframe src="https://www.facebook.com/login.php"></iframe>', False),                          # other path
    ('<iframe src="https://www.facebook.com.evil.example/ads/api/preview_iframe.php"></iframe>', False),
    ('<iframe src="https://user@www.facebook.com/ads/api/preview_iframe.php"></iframe>', False),
    ('<script>alert(1)</script>', False),
    (None, False),
])
def test_only_the_documented_preview_iframe_on_an_allowed_origin_is_accepted(body, ok):
    src = previews.safe_src(body, ["https://www.facebook.com"])
    assert (src == "https://www.facebook.com/ads/api/preview_iframe.php?d=AQ&t=AQ") if ok else src is None


def test_ad_formats_cover_feed_story_and_reels_for_both_platforms():
    assert {previews.ad_format(p, f) for p in ("facebook", "instagram") for f in ("feed", "story", "reels")} == {
        "MOBILE_FEED_STANDARD", "INSTAGRAM_STANDARD", "FACEBOOK_STORY_MOBILE", "INSTAGRAM_STORY", "FACEBOOK_REELS_MOBILE", "INSTAGRAM_REELS"}


def test_a_published_ad_shows_metas_preview_by_reading_only(studio, reference, live_dev_workspace):
    meta = Previewer()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    meta.requests.clear()
    r = admin.get(api(f"/ads/studio/drafts/{d['id']}/preview"), params={"platform": "instagram", "format": "story"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["source"] == "meta" and out["src"].startswith("https://www.facebook.com/ads/api/preview_iframe.php?")
    assert out["adFormat"] == "INSTAGRAM_STORY" and "allow-scripts" in out["sandbox"]
    assert "<iframe" not in r.text and "\\u003ciframe" not in r.text  # Meta's HTML is never passed on
    [(method, path, _b, req)] = meta.requests
    assert (method, path) == ("GET", "id_ads/previews") and req.url.params["ad_format"] == "INSTAGRAM_STORY"
    assert not posts(meta)


def test_a_dry_run_gets_a_labelled_mockup_and_nothing_is_sent(studio, reference, live_dev_workspace):
    meta = Previewer()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = ready(admin)
    meta.requests.clear()
    out = admin.get(api(f"/ads/studio/drafts/{d['id']}/preview")).json()
    assert out["source"] == "mockup" and out["label"] == "Not a Meta preview" and out["src"] is None  # AC-P1-12a
    assert meta.requests == []


@pytest.mark.parametrize("meta", [Previewer(status=400), Previewer(body='<iframe src="https://evil.example/x"></iframe>')])
def test_a_failed_or_unexpected_preview_is_unavailable_never_rendered(studio, reference, live_dev_workspace, meta):
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    r = admin.get(api(f"/ads/studio/drafts/{d['id']}/preview"))
    out = r.json()
    assert out["source"] == "unavailable" and out["src"] is None and TOKEN not in r.text


def test_bad_format_is_refused(studio, reference, live_dev_workspace):
    admin = studio("usr-rahul", meta=Previewer(), **LIVE)
    d = ready(admin)
    assert admin.get(api(f"/ads/studio/drafts/{d['id']}/preview"), params={"format": "carousel"}).status_code == 422


def test_preview_origins_setting_and_web_csp_agree():
    assert Settings(_env_file=None, database_url="postgresql+psycopg://u:p@localhost/x").meta_ads_preview_origins == ["https://www.facebook.com"]
    with pytest.raises(ValueError):
        Settings(_env_file=None, database_url="postgresql+psycopg://u:p@localhost/x", meta_ads_preview_origins="http://www.facebook.com")
    with pytest.raises(ValueError):
        Settings(_env_file=None, database_url="postgresql+psycopg://u:p@localhost/x", meta_ads_preview_origins="https://www.facebook.com/ads")
    conf = (Path(__file__).resolve().parents[2] / "frontend" / "deploy" / "security-headers.conf").read_text(encoding="utf-8")
    frame_src = re.search(r"frame-src ([^;]+);", conf).group(1).split()  # AC-P1-12b: only Meta's preview origin
    assert frame_src == ["https://www.facebook.com"] and "frame-ancestors 'none'" in conf
