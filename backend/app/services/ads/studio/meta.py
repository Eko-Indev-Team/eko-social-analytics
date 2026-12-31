"""Minimal Meta Marketing API client for Ad Studio publishing (port of AdMarketer ``campaign_builder`` live branch,
``geo_resolver`` and ``insights`` live branch).

UNVERIFIED AGAINST REAL META: AdMarketer's own handover says these live paths were "barely exercised"; here they are
tested only with a mocked transport. The token is sent in the ``Authorization`` header (never in a URL), and every error
message is passed through ``clean_error`` so a token or full Graph URL can never reach a log line or an API response.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from dataclasses import dataclass, field

import httpx

from app.services.ads.lead_actions import LEAD_ACTION_TYPES, lead_count  # noqa: F401  (re-exported)

logger = logging.getLogger("nadia.ads.studio")

GRAPH_BASE = "https://graph.facebook.com"
INSIGHT_FIELDS = "date_start,date_stop,reach,impressions,frequency,clicks,ctr,cpc,cpm,spend,actions"


class MetaPublishError(Exception):
    """``ambiguous``: a write was sent but Meta's answer never arrived (timeout, dropped connection, server error), so
    it may or may not have been applied. Such an outcome is recorded as unresolved: never resent automatically and never
    reported as success or failure (it is reconciled in Ads Manager; see the ads safety unit)."""

    def __init__(self, message: str, *, code: int | None = None, token_expired: bool = False, ambiguous: bool = False) -> None:
        super().__init__(message)
        self.safe_message = message
        self.code = code
        self.token_expired = token_expired
        self.ambiguous = ambiguous


def clean_error(msg: object) -> str:
    """AdMarketer ``_clean_error``: Meta errors can echo the request URL incl. the access token."""
    text = str(msg or "")
    low = text.lower()
    if "session has expired" in low or "error validating access token" in low or '"code": 190' in low or ("access token" in low and "expired" in low):
        return "TOKEN_EXPIRED"
    text = re.sub(r"access_token=[^&\s)'\"]+", "access_token=REDACTED", text)
    text = re.sub(r"(?i)bearer\s+[A-Za-z0-9._\-]+", "Bearer REDACTED", text)
    return re.sub(r"https?://graph\.facebook\.com/\S*", "<graph url>", text)[:400]


@dataclass
class MetaConfig:
    token: str = field(repr=False)
    api_version: str
    account_id: str
    page_id: str
    timeout: float = 20.0
    app_secret: str | None = field(default=None, repr=False)
    page_token: str | None = field(default=None, repr=False)


class ReadOnlyViolation(RuntimeError):
    """A read-only client (reconciliation, eligibility) was asked to send a write. Never sent."""


class MetaStudioClient:
    """``read_only``: every non-GET request is refused before it is built (reconciliation and eligibility checks use it,
    so they can never create, activate or change anything). Any write also needs a live workspace's
    ``demo_policy.provider_writes`` scope (DEMO-2)."""

    def __init__(self, cfg: MetaConfig, *, transport: httpx.BaseTransport | None = None, read_only: bool = False) -> None:
        self.cfg = cfg
        self.read_only = read_only
        account = cfg.account_id if cfg.account_id.startswith("act_") else f"act_{cfg.account_id}"
        self.account = account
        self._http = httpx.Client(base_url=f"{GRAPH_BASE}/{cfg.api_version}", transport=transport, timeout=httpx.Timeout(cfg.timeout),
                                  headers={"Authorization": f"Bearer {cfg.token}"}, follow_redirects=False)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> MetaStudioClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ transport
    def _request(self, method: str, path: str, *, token: str | None = None, **kwargs) -> dict:
        if self.cfg.app_secret:
            proof = hmac.new(self.cfg.app_secret.encode(), (token or self.cfg.token).encode(), hashlib.sha256).hexdigest()
            kwargs["params"] = {**kwargs.get("params", {}), "appsecret_proof": proof}
        if token:
            kwargs["headers"] = {"Authorization": f"Bearer {token}"}
        write = method.upper() != "GET"
        if write:
            if self.read_only:
                raise ReadOnlyViolation(f"read-only Meta client refused {method.upper()} {path.split('?')[0]}")
            from app.services.demo_policy import assert_provider_write

            assert_provider_write("ads.write")
        try:
            response = self._http.request(method, path, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise MetaPublishError("Could not reach Meta.") from None  # never sent: a definite failure
        except httpx.TimeoutException:
            raise MetaPublishError("Meta did not respond in time.", ambiguous=write) from None
        except httpx.HTTPError as exc:
            logger.warning("meta studio network error %s", exc.__class__.__name__)
            raise MetaPublishError("The connection to Meta dropped before it answered.", ambiguous=write) from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not response.is_success or (isinstance(body, dict) and "error" in body):
            detail = body.get("error", {}) if isinstance(body, dict) else {}
            code = detail.get("code") if isinstance(detail, dict) else None
            raw = (detail.get("error_user_msg") or detail.get("message")) if isinstance(detail, dict) else None
            message = clean_error(raw or f"HTTP {response.status_code}")
            expired = code == 190 or message == "TOKEN_EXPIRED"
            logger.warning("meta studio error http=%s code=%s path=%s", response.status_code, code, path.split("?")[0])
            if expired:
                raise MetaPublishError("The Meta access token has expired or is invalid (TOKEN_EXPIRED). Create a new token.", code=code,
                                       token_expired=True)
            raise MetaPublishError(f"Meta API error ({response.status_code}): {message}", code=code,
                                   ambiguous=write and response.status_code >= 500)
        return body if isinstance(body, dict) else {}

    # ------------------------------------------------------------------ publishing
    def create(self, edge: str, body: dict) -> str:
        data = self._request("POST", f"/{self.account}/{edge}", json=body)
        if not data.get("id"):
            raise MetaPublishError(f"Meta did not return an id for the new {edge.rstrip('s')}.")
        return str(data["id"])

    def create_lead_form(self, page_id: str, body: dict) -> str:
        """Instant Form on the Page (``POST /{page_id}/leadgen_forms``). Needs a token that may manage the Page's ads
        (pages_manage_ads / leads_retrieval). Not verified against real Meta."""
        if not page_id:
            raise MetaPublishError("A lead form needs the Facebook Page (META_ADS_PAGE_ID).")
        data = self._request("POST", f"/{page_id}/leadgen_forms", json=body, token=self.cfg.page_token)
        if not data.get("id"):
            raise MetaPublishError("Meta did not return an id for the new lead form.")
        return str(data["id"])

    def upload_image(self, content: bytes, content_type: str) -> str:
        ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(content_type, "jpg")
        data = self._request("POST", f"/{self.account}/adimages", files={"filename": (f"ad_image.{ext}", content, content_type)})
        images = data.get("images") or {}
        first = next(iter(images.values()), None) if isinstance(images, dict) else None
        if not isinstance(first, dict) or not first.get("hash"):
            raise MetaPublishError("Meta did not return an image hash for the uploaded picture.")
        return str(first["hash"])

    def upload_video(self, *, size: int, read, content_type: str, chunk_bytes: int = 8 * 1024 * 1024) -> str:
        """``POST /act_X/advideos`` (Marketing API ad-account advideos reference,
        https://developers.facebook.com/docs/marketing-api/reference/ad-account/advideos/). A file up to one part is sent
        as ``source`` (form data); a larger one with the documented resumable phases: ``upload_phase=start`` +
        ``file_size`` → ``upload_session_id`` / ``video_id`` / ``start_offset`` / ``end_offset``; ``transfer`` with
        ``video_file_chunk`` from each ``start_offset`` until start equals end; then ``finish``. ``read(offset, n)``
        returns bytes of the stored file. Sent to graph.facebook.com like every other call (Meta's video guides also name
        graph-video.facebook.com for uploads): not verified against live Meta."""
        ext = "mov" if content_type == "video/quicktime" else "mp4"
        if size <= chunk_bytes:
            data = self._request("POST", f"/{self.account}/advideos", files={"source": (f"ad_video.{ext}", read(0, size), content_type)})
            if not data.get("id"):
                raise MetaPublishError("Meta did not return an id for the uploaded video.")
            return str(data["id"])
        started = self._request("POST", f"/{self.account}/advideos", data={"upload_phase": "start", "file_size": str(size)})
        session, video_id = started.get("upload_session_id"), started.get("video_id")
        if not session or not video_id:
            raise MetaPublishError("Meta did not start the video upload.")
        start, end = int(started.get("start_offset") or 0), int(started.get("end_offset") or 0)
        guard = 0
        while start < end:
            guard += 1
            if guard > 10_000:
                raise MetaPublishError("The video upload did not finish.")
            piece = read(start, end - start)
            answer = self._request("POST", f"/{self.account}/advideos",
                                   data={"upload_phase": "transfer", "upload_session_id": str(session), "start_offset": str(start)},
                                   files={"video_file_chunk": (f"chunk.{ext}", piece, "application/octet-stream")})
            start, end = int(answer.get("start_offset") or 0), int(answer.get("end_offset") or 0)
        finished = self._request("POST", f"/{self.account}/advideos", data={"upload_phase": "finish", "upload_session_id": str(session)})
        if finished.get("success") is False:
            raise MetaPublishError("Meta did not accept the uploaded video.")
        return str(video_id)

    def video_status(self, video_id: str) -> dict:
        """``GET /{video_id}?fields=status``: ``status.video_status`` (ready / processing / error) and
        ``processing_progress`` (Graph API Video reference). Field names not verified live."""
        status = self._request("GET", f"/{video_id}", params={"fields": "status"}).get("status")
        return status if isinstance(status, dict) else {}

    def wait_video_ready(self, video_id: str, *, timeout: float, sleep, poll: float = 3.0) -> None:
        """Wait (bounded) until Meta has processed the video; a creative made earlier may be refused."""
        waited = 0.0
        while True:
            status = self.video_status(video_id)
            state = str(status.get("video_status") or "").lower()
            if state == "ready":
                return
            if state == "error":
                raise MetaPublishError("Meta could not process this video. Try another file (MP4, H.264).")
            if waited >= timeout:
                raise MetaPublishError("Meta is still processing the video. Nothing else was sent; try again in a minute (the upload is kept "
                                       "and reused).")
            sleep(poll)
            waited += poll

    def generate_preview(self, creative: dict, ad_format: str) -> dict:
        """``GET /act_X/generatepreviews?creative=…&ad_format=…`` (a read; ad-account generatepreviews reference). The
        answer's ``data[0].body`` is Meta's iframe HTML, valid for 24 hours."""
        import json as _json

        return self._request("GET", f"/{self.account}/generatepreviews", params={"creative": _json.dumps(creative), "ad_format": ad_format})

    def update_object(self, node_id: str, values: dict) -> None:
        self._request("POST", f"/{node_id}", json=values)

    def copy_campaign(self, campaign_id: str, body: dict) -> dict:
        """``POST /{campaign_id}/copies`` (P1-13). The caller always sends ``status_option=PAUSED``."""
        return self._request("POST", f"/{campaign_id}/copies", json=body)

    def set_status(self, node_id: str, status: str) -> None:
        self.update_object(node_id, {"status": status})

    def account_currency(self) -> str:
        result = self._request("GET", f"/{self.account}", params={"fields": "currency"})
        return str(result.get("currency") or "")

    def search_district(self, name: str, state_hint: str | None) -> dict | None:
        """AdMarketer ``geo_resolver.resolve_district``: Meta location search, India only, state hint disambiguates."""
        data = self._request("GET", "/search", params={"type": "adgeolocation", "q": name, "location_types": '["city","region"]', "limit": 5})
        candidates = [row for row in data.get("data", []) if isinstance(row, dict) and row.get("country_code") == "IN"]
        if not candidates:
            return None
        if state_hint:
            for c in candidates:
                if c.get("region") == state_hint:
                    return c
        return candidates[0]

    def search_region(self, state: str) -> dict | None:
        """One Indian state / UT as a Meta region (``{"key", "name", ...}``), or ``None`` when no region matches by name.

        Targeting search with ``type=adgeolocation``, ``location_types=["region"]`` and ``country_code=IN``
        (https://developers.facebook.com/docs/marketing-api/audiences/reference/targeting-search). Only an exact name
        match (official name or a known alias, see ``targeting.canonical_state``) of type ``region`` in India is accepted:
        never the first fuzzy hit, so "Punjab" can never become a region of another country. NOT verified against live
        Meta: Meta's spelling of a few regions (for example the merged UT "Dadra and Nagar Haveli and Daman and Diu",
        or Ladakh) may differ, in which case the publish is refused with that state named."""
        from .targeting import canonical_state

        data = self._request("GET", "/search", params={"type": "adgeolocation", "q": state, "location_types": '["region"]',
                                                         "country_code": "IN", "limit": 10})
        for row in data.get("data", []):
            if not isinstance(row, dict) or row.get("country_code") != "IN" or row.get("type", "region") != "region":
                continue
            if row.get("key") and canonical_state(row.get("name")) == state:
                return row
        return None

    # ------------------------------------------------------------------ reads (reconciliation, eligibility; never write)
    def read_object(self, node_id: str, fields: str) -> dict:
        """``GET /{id}?fields=…`` for an object NADIA already knows (status read-back, budget, name)."""
        return self._request("GET", f"/{node_id}", params={"fields": fields})

    def list_edge(self, path: str, fields: str, *, filtering: list[dict] | None = None, limit: int = 50) -> list[dict]:
        """One page of an edge (``/{campaign}/adsets``, ``/act_X/campaigns``, …). ``filtering`` is Meta's Graph filter
        syntax; its support per edge is a contract item to verify live (Kind M), so callers also match client-side."""
        import json as _json

        params: dict = {"fields": fields, "limit": limit}
        if filtering:
            params["filtering"] = _json.dumps(filtering)
        data = self._request("GET", path if path.startswith("/") else f"/{path}", params=params)
        return [row for row in data.get("data") or [] if isinstance(row, dict)]

    def account_health(self, *, billing: bool = False) -> dict:
        """Ad account fields Meta documents for spending eligibility (Marketing API ad-account reference). The caller
        never fills in a missing field: absent means unknown. ``billing`` adds ``balance`` (bill amount due) and
        ``is_prepay_account`` for the outstanding-balance card, in the same read; eligibility checks leave it off so a
        field the token may not see (``is_prepay_account`` needs the ADVERTISE or MANAGE task) can never block them."""
        fields = "account_status,disable_reason,currency,spend_cap,amount_spent,name"
        if billing:
            fields += ",balance,is_prepay_account"
        return self._request("GET", f"/{self.account}", params={"fields": fields})

    # ------------------------------------------------------------------ token assets
    def ad_accounts(self) -> list[dict]:
        """Ad accounts this token may use (``/me/adaccounts``). With an Instagram Unified-login token these are the ad
        accounts the person selected when connecting."""
        data = self._request("GET", "/me/adaccounts", params={"fields": "account_id,name,account_status", "limit": 50})
        return [row for row in data.get("data", []) if isinstance(row, dict) and row.get("account_id")]

    # ------------------------------------------------------------------ insights
    def campaign_insights(self, campaign_id: str, *, date_preset: str = "maximum") -> dict | None:
        """One campaign's insights over an explicit window (``maximum`` = since the ad started, ``today`` = today in the
        ad account's own timezone). Never Meta's unnamed default window (M-27)."""
        data = self._request("GET", f"/{campaign_id}/insights", params={"fields": INSIGHT_FIELDS, "date_preset": date_preset})
        rows = data.get("data") or []
        return rows[0] if rows and isinstance(rows[0], dict) else None

    def account_timezone(self) -> str | None:
        """The ad account's ``timezone_name`` (Meta's ``today`` is a day in this timezone). Absent → None, never guessed."""
        value = self._request("GET", f"/{self.account}", params={"fields": "timezone_name"}).get("timezone_name")
        return str(value) if value else None


def parse_insights(row: dict | None) -> dict | None:
    """Meta insights row → metrics. No row → ``None`` (unavailable), never zeros: "Meta sent nothing" and "spent 0" are
    different facts (M-19). Leads use the shared :func:`lead_count` (larger of the two lead types, never the sum, M-17)."""
    if not row:
        return None
    leads = lead_count(row.get("actions"))

    def f(key: str) -> float:
        try:
            return float(row.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    spend = f("spend")
    return {"reach": int(f("reach")), "impressions": int(f("impressions")), "frequency": f("frequency"), "clicks": int(f("clicks")),
            "ctr": f("ctr"), "cpc": f("cpc"), "cpm": f("cpm"), "spend": spend, "leads": leads, "cpa": round(spend / leads, 2) if leads else None}
