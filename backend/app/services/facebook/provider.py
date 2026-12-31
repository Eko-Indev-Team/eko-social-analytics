"""HTTP client for Facebook Pages (Graph API on graph.facebook.com), used with Facebook Login for Business.

Endpoints (developers.facebook.com/docs/pages-api and /docs/facebook-login, Graph API v26):

* ``https://www.facebook.com/<version>/dialog/oauth``         login dialog (``scope`` or a Login for Business ``config_id``)
* ``GET /oauth/access_token`` (code)                           code → short-lived user token (single use, never retried)
* ``GET /oauth/access_token`` (``grant_type=fb_exchange_token``) → long-lived user token
* ``GET /me/permissions``                                      permissions the person granted
* ``GET /me/accounts``                                         Pages + their Page tokens (long-lived when the user token is)
* ``GET /<PAGE_ID>``, ``/<PAGE_ID>/posts``, ``/<PAGE_ID>/scheduled_posts``, ``/<PAGE_ID>/insights``
* ``GET /<POST_ID>``, ``/<POST_ID>/insights``, ``/<POST_ID>/comments``
* ``POST /<PAGE_ID>/feed`` (text / link), ``POST /<PAGE_ID>/photos`` (multipart ``source``), ``DELETE /<POST_ID>``
* ``POST /<COMMENT_ID>/comments`` (reply), ``POST /<COMMENT_ID>`` (``is_hidden``), ``DELETE /<COMMENT_ID>``

Every call carries ``appsecret_proof`` (HMAC-SHA256 of the token with the app secret), has an explicit timeout, and
transient failures are retried a bounded number of times (writes are never retried in-request, so a post is never created
twice). Errors become :class:`FacebookError` with a safe message: tokens, the app secret and provider payloads never reach
logs, API responses or exception text.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import random
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import Settings
from app.services.instagram.provider import ProviderError, _classify, _message_ids


def _guard_write(operation: str) -> None:
    """DEMO-2 provider boundary: a mutation runs only inside a live workspace's ``demo_policy.provider_writes`` scope."""
    from app.services.demo_policy import assert_provider_write

    assert_provider_write(operation)


GRAPH_HOST = "https://graph.facebook.com"
# Video uploads go to Meta's video host (developers.facebook.com/docs/video-api/guides/publishing and
# developers.facebook.com/docs/graph-api/reference/page/videos/). Not yet verified against the live API.
GRAPH_VIDEO_HOST = "https://graph-video.facebook.com"
DIALOG_HOST = "https://www.facebook.com"
MAX_PAGES = 100

PAGE_FIELDS = "id,name,category,followers_count,fan_count,picture{url}"
POST_FIELDS = ("id,message,permalink_url,created_time,status_type,full_picture,shares,is_published,scheduled_publish_time,"
               "likes.summary(true).limit(0),comments.summary(true).limit(0)")
SCHEDULED_FIELDS = "id,message,permalink_url,created_time,full_picture,is_published,scheduled_publish_time"
COMMENT_FIELDS = "id,message,created_time,from{id,name},like_count,is_hidden,parent{id}"
POSTS_PAGE_SIZE = 50  # posts per call: the size Meta has answered with POST_FIELDS (likes/comments summaries)
MESSAGE_FIELDS = "id,created_time,from,to,message,attachments"

logger = logging.getLogger("nadia.facebook")
for _noisy in ("httpx", "httpcore"):  # httpx logs full URLs (with access_token) at INFO
    logging.getLogger(_noisy).setLevel(logging.WARNING)


class FacebookError(ProviderError):
    """A failed Graph API call, classified (same kinds as the Instagram client)."""

    MESSAGES = {
        "token_invalid": "Facebook rejected the Page access token (expired, revoked or the password changed). Reconnect the Page.",
        "permission_denied": "Facebook did not allow this request; a required Page permission may not be granted.",
        "rate_limited": "Facebook's rate limit was reached. Try again later.",
        "invalid_request": "Facebook rejected the request.",
        "not_found": "The Facebook object no longer exists or is not accessible.",
        "unavailable": "Facebook is temporarily unavailable or did not respond in time.",
        "bad_response": "Facebook returned an unexpected response.",
    }

    @classmethod
    def from_response(cls, response: httpx.Response) -> FacebookError:
        base = _classify(response)
        kind = base.kind
        if response.status_code == 401 and kind == "invalid_request":
            kind = "token_invalid"
        return cls(kind, provider_code=base.provider_code, subcode=base.subcode, http_status=base.http_status, retry_after=base.retry_after)


class FacebookClient:
    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        if not settings.facebook_configured:
            raise RuntimeError("Facebook integration is not configured")
        self._settings = settings
        self._version = settings.facebook_graph_api_version
        self._sleep = sleep
        self._http = httpx.Client(transport=transport, timeout=httpx.Timeout(settings.facebook_http_timeout_seconds),
                                  follow_redirects=False, headers={"Accept": "application/json"})

    @property
    def api_version(self) -> str:
        return self._version

    def close(self) -> None:
        self._http.close()

    @property
    def _secret(self) -> str:
        assert self._settings.facebook_app_secret is not None
        return self._settings.facebook_app_secret.get_secret_value()

    # ------------------------------------------------------------------ OAuth
    def authorize_url(self, state: str) -> str:
        params = {"client_id": self._settings.facebook_app_id, "redirect_uri": self._settings.facebook_redirect_uri,
                  "response_type": "code", "state": state}
        if self._settings.facebook_config_id:
            params["config_id"] = self._settings.facebook_config_id
        else:
            params["scope"] = ",".join(self._settings.facebook_oauth_scopes)
        return f"{DIALOG_HOST}/{self._version}/dialog/oauth?{urlencode(params)}"

    def exchange_code(self, code: str) -> str:
        params = {"client_id": self._settings.facebook_app_id, "client_secret": self._secret,
                  "redirect_uri": self._settings.facebook_redirect_uri, "code": code}
        return self._token(self._request("GET", self._url("oauth/access_token"), params=params, retry=False))

    def token_info(self, token: str) -> dict:
        info = self._request("GET", self._url("debug_token"), params={
            "input_token": token, "access_token": f"{self._settings.facebook_app_id}|{self._secret}",
        }).get("data")
        return info if isinstance(info, dict) else {}

    def business_identity(self, token: str) -> dict:
        return self._get("me", token, {"fields": "client_business_id"})

    def business_ad_accounts(self, token: str) -> list[dict]:
        return self._business_assets("me/adaccounts", token, "id,account_id,name,user_tasks")

    def subscribe_page(self, page_token: str, page_id: str, *, include_leads: bool, include_messages: bool = False) -> None:
        _guard_write("facebook.subscribe_page")
        fields = ",".join(["feed", *(["leadgen"] if include_leads else []), *(["messages"] if include_messages else [])])
        self._ok(self._post(f"{page_id}/subscribed_apps", page_token, {"subscribed_fields": fields}))

    def unsubscribe_page(self, page_token: str, page_id: str) -> None:
        """Remove this app's webhook subscription for the Page (``DELETE /<PAGE_ID>/subscribed_apps``)."""
        _guard_write("facebook.unsubscribe_page")
        self._ok(self._request("DELETE", self._url(f"{page_id}/subscribed_apps"), params=self._auth(page_token), retry=False))

    def user_id(self, user_token: str) -> str | None:
        """App-scoped ID of the person who logged in (legacy User flow); matched by signed Meta callbacks."""
        value = str(self._get("me", user_token, {"fields": "id"}).get("id") or "")
        return value if value.isascii() and value.isdigit() and len(value) <= 32 else None

    def page_instagram_account(self, page_token: str, page_id: str) -> dict | None:
        """The Instagram professional account linked to the Page (``instagram_business_account``), or None."""
        body = self._get(page_id, page_token, {"fields": "instagram_business_account{id,username}"})
        account = body.get("instagram_business_account")
        if not isinstance(account, dict):
            return None
        account_id = str(account.get("id") or "")
        if not (account_id.isascii() and account_id.isdigit() and len(account_id) <= 32):
            return None
        return {"id": account_id, "username": str(account.get("username") or "")[:64] or None}

    def ad_account_pixels(self, token: str, ad_account_id: str) -> list[dict]:
        """ADS-OAUTH-2: Pixels / Datasets the ad account can use (Marketing API ``act_<id>/adspixels``; id and name only).
        Read with the business credential; the live response shape is not yet verified against real Meta."""
        return self._business_assets(f"act_{ad_account_id}/adspixels", token, "id,name")

    def lead_forms(self, token: str, page_id: str) -> list[dict]:
        return self._business_assets(f"{page_id}/leadgen_forms", token, "id,name,status")

    def _business_assets(self, path: str, token: str, fields: str) -> list[dict]:
        rows: list[dict] = []
        params = {"fields": fields, "limit": "50"}
        for _ in range(20):
            batch, after = self._page(self._get(path, token, params))
            rows.extend(row for row in batch if isinstance(row, dict))
            if not after:
                return rows
            params["after"] = after
        return rows

    def exchange_long_lived(self, user_token: str) -> str:
        params = {"grant_type": "fb_exchange_token", "client_id": self._settings.facebook_app_id, "client_secret": self._secret,
                  "fb_exchange_token": user_token}
        return self._token(self._request("GET", self._url("oauth/access_token"), params=params))

    def granted_permissions(self, user_token: str) -> list[str]:
        rows = self._data(self._get("me/permissions", user_token, {}))
        return sorted({str(r["permission"]) for r in rows if r.get("status") == "granted" and r.get("permission")})

    def pages(self, user_token: str) -> list[dict[str, Any]]:
        """Pages the person picked in the dialog, each with its own Page access token."""
        pages: list[dict] = []
        after: str | None = None
        while len(pages) < MAX_PAGES:
            params = {"fields": f"{PAGE_FIELDS},access_token,tasks", "limit": "50"}
            if after:
                params["after"] = after
            rows, after = self._page(self._get("me/accounts", user_token, params))
            pages.extend(rows)
            if after is None:
                break
        return pages[:MAX_PAGES]

    # ------------------------------------------------------------------ reads
    def page(self, token: str, page_id: str) -> dict[str, Any]:
        return self._get(page_id, token, {"fields": PAGE_FIELDS})

    def posts(self, token: str, page_id: str, *, limit: int) -> tuple[list[dict[str, Any]], bool]:
        """Published posts, newest first, following Meta's paging up to ``limit`` (a single call only ever returned the
        newest page, so older posts were never stored). The flag says whether the Page's oldest post was reached."""
        rows: list[dict[str, Any]] = []
        params = {"fields": POST_FIELDS, "limit": str(min(limit, POSTS_PAGE_SIZE))}
        for _ in range(2 * -(-limit // POSTS_PAGE_SIZE)):  # bounded: a cursor that never ends cannot loop forever
            batch, after = self._page(self._get(f"{page_id}/posts", token, params))
            rows.extend(batch)
            if after is None:
                return rows[:limit], len(rows) <= limit
            if len(rows) >= limit:
                break
            params = {**params, "after": after}
        return rows[:limit], False

    def scheduled_posts(self, token: str, page_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        rows, _ = self._page(self._get(f"{page_id}/scheduled_posts", token, {"fields": SCHEDULED_FIELDS, "limit": str(min(limit, 100))}))
        return rows

    def post(self, token: str, post_id: str) -> dict[str, Any]:
        return self._get(post_id, token, {"fields": POST_FIELDS})

    def insights(self, token: str, object_id: str, metric: str, *, period: str | None = None, since: int | None = None,
                 until: int | None = None) -> list[dict[str, Any]]:
        params = {"metric": metric}
        if period:
            params["period"] = period
        if since is not None:
            params["since"] = str(since)
        if until is not None:
            params["until"] = str(until)
        return self._data(self._get(f"{object_id}/insights", token, params))

    def comments(self, token: str, post_id: str, *, limit: int = 100) -> tuple[list[dict[str, Any]], bool]:
        """(comments incl. replies, complete) — ``complete`` is False when more pages exist."""
        rows, after = self._page(self._get(f"{post_id}/comments", token, {
            "fields": COMMENT_FIELDS, "filter": "stream", "order": "reverse_chronological", "limit": str(limit)}))
        return rows, after is None

    # ------------------------------------------------------------------ writes (never retried in-request)
    def create_feed_post(self, token: str, page_id: str, data: dict[str, str]) -> str:
        _guard_write("facebook.create_post")
        body = self._post(f"{page_id}/feed", token, data)
        return self._id(body)

    def create_photo_post(self, token: str, page_id: str, data: dict[str, str], image: bytes, content_type: str = "image/jpeg") -> str:
        _guard_write("facebook.create_post")
        body = self._post(f"{page_id}/photos", token, data, files={"source": ("photo.jpg", image, content_type)})
        post_id = body.get("post_id")
        return str(post_id) if isinstance(post_id, str | int) and str(post_id) else self._id(body)

    def upload_unpublished_photo(self, token: str, page_id: str, image: bytes, content_type: str = "image/jpeg", *,
                                 temporary: bool = False) -> str:
        """Multi-photo posts, step 1: ``POST /<PAGE_ID>/photos`` with ``published=false`` returns a photo id for
        ``attached_media``. A photo used in a *scheduled* post must be uploaded with ``temporary=true``
        (developers.facebook.com/docs/graph-api/reference/page/photos/). Unused unpublished photos are removed by Meta
        after about 24 hours. Not yet verified against the live API."""
        _guard_write("facebook.create_post")
        data = {"published": "false"}
        if temporary:
            data["temporary"] = "true"
        return self._id(self._post(f"{page_id}/photos", token, data, files={"source": ("photo.jpg", image, content_type)}))

    def create_video_post(self, token: str, page_id: str, data: dict[str, str], video: bytes, content_type: str = "video/mp4",
                          thumb: bytes | None = None) -> str:
        """``POST /<PAGE_ID>/videos`` (non-resumable, ``source`` as form data) with ``description``, ``title``, and for a
        scheduled post ``published=false`` + ``scheduled_publish_time``; ``thumb`` is the optional thumbnail picture
        (developers.facebook.com/docs/graph-api/reference/page/videos/). Returns the *video* id. Not yet verified live."""
        _guard_write("facebook.create_post")
        files: dict = {"source": ("video.mp4", video, content_type)}
        if thumb:
            files["thumb"] = ("thumb.jpg", thumb, "image/jpeg")
        url = f"{GRAPH_VIDEO_HOST}/{self._version}/{page_id}/videos"
        return self._id(self._request("POST", url, params=self._auth(token), data=data, files=files, retry=False))

    def reschedule_post(self, token: str, post_id: str, scheduled_publish_time: int, message: str | None = None) -> None:
        """Move a scheduled Page post: ``POST /<PAGE_POST_ID>`` with ``scheduled_publish_time`` (and ``message``); Meta
        answers ``{"success": true}``. Documented on developers.facebook.com/docs/graph-api/reference/page-post/
        ("Updating"); only posts made by this app can be updated (developers.facebook.com/docs/pages-api/posts).
        Not yet verified against the live API."""
        _guard_write("facebook.edit_post")
        data = {"scheduled_publish_time": str(scheduled_publish_time)}
        if message is not None:
            data["message"] = message
        body = self._post(post_id, token, data)
        if body.get("success") is not True:
            raise FacebookError("bad_response")

    def create_comment(self, token: str, object_id: str, message: str) -> str:
        """Post calendar first comment: ``POST /<POST_ID>/comments`` as the Page (needs pages_manage_engagement;
        developers.facebook.com/docs/graph-api/reference/object/comments/). Never retried. Not yet verified live."""
        _guard_write("facebook.create_comment")
        return self._id(self._post(f"{object_id}/comments", token, {"message": message}))

    def edit_post_message(self, token: str, post_id: str, message: str) -> None:
        """P1-21c: ``POST /<POST_ID>`` with ``message``; Meta answers ``{"success": true}``."""
        _guard_write("facebook.edit_post")
        body = self._post(post_id, token, {"message": message})
        if body.get("success") is not True:
            raise FacebookError("bad_response")

    def delete_object(self, token: str, object_id: str) -> None:
        _guard_write("facebook.delete_object")
        self._ok(self._request("DELETE", self._url(object_id), params=self._auth(token), retry=False))

    def reply_to_comment(self, token: str, comment_id: str, message: str) -> str:
        _guard_write("facebook.reply_to_comment")
        return self._id(self._post(f"{comment_id}/comments", token, {"message": message}))

    def set_comment_hidden(self, token: str, comment_id: str, hidden: bool) -> None:
        _guard_write("facebook.set_comment_hidden")
        self._ok(self._post(comment_id, token, {"is_hidden": "true" if hidden else "false"}))

    # ------------------------------------------------------------------ Messenger (P1-1; MESSAGING_ENABLED only)
    def message(self, token: str, mid: str) -> dict[str, Any]:
        """``GET /<MESSAGE_ID>`` with the Page token: the message a webhook announced (the webhook log keeps no text)."""
        return self._get(mid, token, {"fields": MESSAGE_FIELDS})

    def conversations_page(self, token: str, page_id: str, *, platform: str = "messenger", limit: int = 25,
                           after: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
        """Conversations API (old-conversation import): ``GET /<PAGE_ID>/conversations?platform=messenger`` with the Page
        token, most recently updated first, one cursor page at a time."""
        params = {"platform": platform, "fields": "id,updated_time", "limit": str(limit)}
        if after:
            params["after"] = after
        return self._page(self._get(f"{page_id}/conversations", token, params))

    def conversation_message_ids(self, token: str, conversation_id: str) -> list[str]:
        """``GET /<CONVERSATION_ID>?fields=messages``: message ids, newest first (details only for the 20 most recent)."""
        return _message_ids(self._get(conversation_id, token, {"fields": "messages"}), FacebookError)

    def send_message(self, token: str, page_id: str, recipient_id: str, text: str, *, tag: str | None = None) -> str:
        """``POST /<PAGE_ID>/messages`` (Send API) as the Page; never retried, so a reply is never sent twice. Returns the mid.
        Without ``tag`` the message is a standard RESPONSE (inside 24 h); ``HUMAN_AGENT`` needs Meta's Human Agent approval."""
        _guard_write("facebook.send_message")
        data = {"recipient": json.dumps({"id": recipient_id}), "message": json.dumps({"text": text}),
                "messaging_type": "MESSAGE_TAG" if tag else "RESPONSE"}
        if tag:
            data["tag"] = tag
        body = self._post(f"{page_id}/messages", token, data)
        mid = body.get("message_id")
        if not isinstance(mid, str) or not mid:
            raise FacebookError("bad_response")
        return mid

    # ------------------------------------------------------------------ plumbing
    def _url(self, path: str) -> str:
        return f"{GRAPH_HOST}/{self._version}/{path}"

    def _auth(self, token: str) -> dict[str, str]:
        proof = hmac.new(self._secret.encode(), token.encode(), hashlib.sha256).hexdigest()
        return {"access_token": token, "appsecret_proof": proof}

    def _get(self, path: str, token: str, params: dict[str, str]) -> dict:
        return self._request("GET", self._url(path), params={**params, **self._auth(token)})

    def _post(self, path: str, token: str, data: dict[str, str], files: dict | None = None) -> dict:
        return self._request("POST", self._url(path), params=self._auth(token), data=data, files=files, retry=False)

    @staticmethod
    def _token(body: dict) -> str:
        token = body.get("access_token")
        if not isinstance(token, str) or not token:
            raise FacebookError("bad_response")
        return token

    @staticmethod
    def _id(body: dict) -> str:
        value = body.get("id")
        if not isinstance(value, str | int) or not str(value):
            raise FacebookError("bad_response")
        return str(value)

    @staticmethod
    def _ok(body: dict) -> None:
        if body.get("success") is False:
            raise FacebookError("invalid_request")

    @staticmethod
    def _page(body: dict) -> tuple[list[dict], str | None]:
        page = body.get("data")
        if not isinstance(page, list):
            raise FacebookError("bad_response")
        rows = [row for row in page if isinstance(row, dict) and row.get("id")]
        paging = body.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        return rows, (after if paging.get("next") and after and page else None)

    @staticmethod
    def _data(body: dict) -> list[dict]:
        data = body.get("data")
        if not isinstance(data, list):
            raise FacebookError("bad_response")
        return [row for row in data if isinstance(row, dict)]

    def _request(self, method: str, url: str, *, params: dict | None = None, data: dict | None = None, files: dict | None = None,
                 retry: bool = True) -> dict:
        if method.upper() != "GET":
            # DEMO-2, central provider boundary: every non-GET Graph request of this client is a mutation (posts, comments,
            # webhook subscriptions, deletions), whichever method or caller reaches it.
            _guard_write(f"facebook.{method.lower()}")
        attempts = 1 + (self._settings.facebook_http_max_retries if retry else 0)
        endpoint = _shape(url.split("?")[0].replace(GRAPH_VIDEO_HOST, "").replace(GRAPH_HOST, "").replace(f"/{self._version}/", "/"))
        last: FacebookError | None = None
        for attempt in range(attempts):
            if attempt:
                base = self._settings.facebook_retry_backoff_seconds * (2 ** (attempt - 1))
                self._sleep(base + random.uniform(0, base))
            try:
                response = self._http.request(method, url, params=params, data=data, files=files)
            except httpx.TimeoutException:
                last = FacebookError("unavailable")
                logger.warning("Facebook API timeout (%s %s, attempt %d)", method, endpoint, attempt + 1)
                continue
            except httpx.HTTPError as exc:
                last = FacebookError("unavailable")
                logger.warning("Facebook API network error %s (%s %s)", exc.__class__.__name__, method, endpoint)
                continue
            if response.is_success:
                try:
                    body = response.json()
                except ValueError:
                    raise FacebookError("bad_response", http_status=response.status_code) from None
                if body is True:  # some DELETE/POST edges answer a bare `true`
                    return {"success": True}
                if not isinstance(body, dict):
                    raise FacebookError("bad_response", http_status=response.status_code)
                return body
            last = FacebookError.from_response(response)
            logger.warning("Facebook API error kind=%s code=%s subcode=%s http=%s (%s %s)",
                           last.kind, last.provider_code, last.subcode, response.status_code, method, endpoint)
            if last.kind != "unavailable":
                raise last
        assert last is not None
        raise last


def _shape(endpoint: str) -> str:
    """Replace numeric / compound object IDs so logs never identify Pages, posts or comments."""
    return "/".join("{id}" if part.replace("_", "").isdigit() else part for part in endpoint.split("/"))
