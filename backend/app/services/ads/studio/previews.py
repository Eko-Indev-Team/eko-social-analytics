"""P1-12: ad previews. A published ad's preview comes from Meta (``GET /{ad_id}/previews?ad_format=…``, a read); a draft
not on Meta gets NADIA's own mock-up, always labelled "Not a Meta preview".

Documented Meta contract (Marketing API ad previews reference and guide):
- ``GET /{ad_id}/previews`` (also ``/{creative_id}/previews``, ``/act_X/generatepreviews``) with the required
  ``ad_format``; the answer is ``{data: [{body}]}`` where ``body`` is HTML: an ``<iframe src="https://www.facebook.com/
  ads/api/preview_iframe.php?…">``, "only valid for 24 hours";
- ad_format values used: MOBILE_FEED_STANDARD, INSTAGRAM_STANDARD, FACEBOOK_STORY_MOBILE, INSTAGRAM_STORY,
  FACEBOOK_REELS_MOBILE, INSTAGRAM_REELS.

Safety: Meta's HTML is never passed to the browser. NADIA extracts the iframe ``src`` and returns it only when it is
``https``, on a configured preview origin (``META_ADS_PREVIEW_ORIGINS``, default ``https://www.facebook.com``) and on
the documented path; the browser frames it in a sandboxed iframe whose origin the page CSP ``frame-src`` allows.

A Meta preview *before* publishing is "Preview on Meta" (``meta_preview.py``): ``/act_X/generatepreviews`` needs a
creative spec whose media is already on Meta, so that action uploads the draft's media first (write-policy action
``upload_media``, ``ads:manage``, audited) and reuses this module's ``safe_src`` rules. This module never uploads.
Not established: whether the preview iframe renders inside a sandbox with these flags (verify live, Kind M).
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import UnprocessableError
from app.models import AdsStudioDraft

from .meta import MetaPublishError

AD_FORMATS = {
    ("facebook", "feed"): "MOBILE_FEED_STANDARD",
    ("instagram", "feed"): "INSTAGRAM_STANDARD",
    ("facebook", "story"): "FACEBOOK_STORY_MOBILE",
    ("instagram", "story"): "INSTAGRAM_STORY",
    ("facebook", "reels"): "FACEBOOK_REELS_MOBILE",
    ("instagram", "reels"): "INSTAGRAM_REELS",
}
PREVIEW_PATH = "/ads/api/preview_iframe.php"
SANDBOX = "allow-scripts allow-same-origin allow-popups"
NOT_META = "Not a Meta preview"
_SRC = re.compile(r"""<iframe\b[^>]*?\bsrc\s*=\s*(["'])(.*?)\1""", re.IGNORECASE | re.DOTALL)


def ad_format(platform: str, fmt: str) -> str:
    try:
        return AD_FORMATS[(platform, fmt)]
    except KeyError:
        raise UnprocessableError("Choose facebook or instagram, and feed, story or reels.", details={"field": "format"}) from None


def safe_src(body: str | None, origins: list[str]) -> str | None:
    """The iframe ``src`` from Meta's preview HTML, only when it is on an allowed origin and the documented path."""
    match = _SRC.search(body or "")
    if not match:
        return None
    src = html.unescape(match.group(2)).strip()
    parts = urlsplit(src)
    origin = f"{parts.scheme}://{parts.netloc}".lower()
    if parts.scheme != "https" or origin not in {o.lower().rstrip("/") for o in origins} or parts.path != PREVIEW_PATH:
        return None
    if parts.username or parts.password or parts.port:
        return None
    return src


def preview(db: Session, settings: Settings, draft: AdsStudioDraft, *, platform: str, fmt: str, transport=None) -> dict:
    from . import service as studio

    code = ad_format(platform, fmt)
    base = {"platform": platform, "format": fmt, "adFormat": code, "sandbox": SANDBOX, "origins": list(settings.meta_ads_preview_origins)}
    ad_id = (draft.meta_ids or {}).get("ad_id")
    if draft.mode != "live" or not ad_id:
        return {**base, "source": "mockup", "label": NOT_META, "src": None, "reason": "not_on_meta",
                "note": "Meta previews are shown after publishing; this is NADIA's own mock-up of the copy and picture."}
    try:
        with studio._client_for(db, settings, draft, transport) as client:
            data = client._request("GET", f"/{ad_id}/previews", params={"ad_format": code})
    except MetaPublishError as exc:
        return {**base, "source": "unavailable", "label": NOT_META, "src": None, "reason": "meta_error", "note": exc.safe_message}
    rows = [r for r in (data or {}).get("data") or [] if isinstance(r, dict)]
    src = safe_src(rows[0].get("body") if rows else None, settings.meta_ads_preview_origins)
    if src is None:
        return {**base, "source": "unavailable", "label": NOT_META, "src": None, "reason": "unexpected_preview",
                "note": "Meta's answer was not a preview NADIA can show safely, so none is shown."}
    return {**base, "source": "meta", "label": "Meta preview", "src": src, "reason": None,
            "note": "Rendered by Meta; Meta's preview link is valid for 24 hours."}
