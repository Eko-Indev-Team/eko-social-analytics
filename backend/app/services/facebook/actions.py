"""Facebook Page writes done in the request: create / delete posts, refresh one post, reply to / hide / delete comments.

Each action first calls the Graph API and only then changes our tables, so the database never claims something Meta
refused. Provider failures become clear API errors; a rejected token also marks the Page ``expired``.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError, ConflictError, NotFoundError, UnprocessableError
from app.models import FacebookComment, FacebookPage, FacebookPost, FacebookVideoAsset, InstagramPublishAsset
from app.services.common import utcnow
from app.services.demo_policy import ensure_provider_writes_allowed, provider_writes
from app.services.instagram.crypto import TokenCipher, TokenDecryptError

from . import connections as conn
from . import sync
from .provider import FacebookClient, FacebookError

MAX_MESSAGE = 63_206  # Facebook's post length limit
MAX_COMMENT = 8_000
SCHEDULE_MIN = timedelta(minutes=10)
SCHEDULE_MAX = timedelta(days=30)
PHOTOS_MIN, PHOTOS_MAX = 2, 10   # a multi-photo post (NADIA's own cap; Meta documents no number)
MAX_VIDEO_TITLE = 255


class FacebookActionError(ApiError):
    """A Graph API failure during a user action (safe message, no provider payload)."""

    STATUS = {"token_invalid": 409, "permission_denied": 409, "rate_limited": 429, "unavailable": 503, "not_found": 404,
              "invalid_request": 422, "bad_response": 502}
    CODES = {"token_invalid": "facebook_token_expired", "permission_denied": "facebook_permission_missing",
             "rate_limited": "facebook_rate_limited", "unavailable": "facebook_unavailable", "not_found": "facebook_not_found",
             "invalid_request": "facebook_rejected", "bad_response": "facebook_bad_response"}

    def __init__(self, exc: FacebookError) -> None:
        super().__init__(exc.safe_message, details={"kind": exc.kind})
        self.status_code = self.STATUS.get(exc.kind, 502)
        self.code = self.CODES.get(exc.kind, "facebook_error")


def _token(db: Session, cipher: TokenCipher, page: FacebookPage) -> str:
    try:
        return conn.page_token(cipher, page)
    except TokenDecryptError:
        conn.mark_expired(page, "The stored Page token can no longer be decrypted. Reconnect the Page.")
        db.commit()
        raise ConflictError("This Facebook Page needs to be reconnected.", details={"status": "expired"}) from None


def _fail(db: Session, page: FacebookPage, exc: FacebookError) -> FacebookActionError:
    if exc.kind == "token_invalid":
        conn.mark_expired(page)
        db.commit()  # keep the status change even though the request fails
    elif exc.kind == "permission_denied":
        conn.mark_action_required(page)
        db.commit()
    return FacebookActionError(exc)


# ------------------------------------------------------------------------------------ posts
@dataclass
class NewPost:
    message: str | None
    link: str | None
    image_asset_id: str | None
    scheduled_at: datetime | None
    # Post calendar: several photos in one post, or a video (with an optional JPEG thumbnail and title).
    photo_asset_ids: list[str] = field(default_factory=list)
    video_asset_id: str | None = None
    thumbnail_asset_id: str | None = None
    title: str | None = None


@dataclass
class PostMedia:
    kind: str  # text | link | photo | photos | video
    photos: list[InstagramPublishAsset] = field(default_factory=list)
    video: FacebookVideoAsset | None = None
    thumbnail: InstagramPublishAsset | None = None
    title: str | None = None


def validate_media(db: Session, body: NewPost, *, link: str | None) -> PostMedia:
    """The photos / video of a post (the single picture is checked by ``validate_post``)."""
    photo_ids = list(dict.fromkeys(body.photo_asset_ids or []))
    if photo_ids and (body.video_asset_id or body.image_asset_id or link):
        raise UnprocessableError("A post can have several photos, or one picture, a video or a link, not a mix.")
    if body.video_asset_id and (body.image_asset_id or link):
        raise UnprocessableError("A video post cannot also have a link or a picture.")
    if body.thumbnail_asset_id and not body.video_asset_id:
        raise UnprocessableError("A thumbnail can only be added to a video.")
    title = (body.title or "").strip() or None
    if title and not body.video_asset_id:
        raise UnprocessableError("A title can only be added to a video.")
    if title and len(title) > MAX_VIDEO_TITLE:
        raise UnprocessableError(f"The video title is too long (max {MAX_VIDEO_TITLE} characters).")
    if photo_ids:
        if not PHOTOS_MIN <= len(photo_ids) <= PHOTOS_MAX:
            raise UnprocessableError(f"A multi-photo post needs {PHOTOS_MIN} to {PHOTOS_MAX} pictures.")
        photos = []
        for asset_id in photo_ids:
            asset = db.get(InstagramPublishAsset, asset_id)  # tenant-filtered
            if asset is None:
                raise NotFoundError("Picture", asset_id)
            photos.append(asset)
        return PostMedia(kind="photos", photos=photos)
    if body.video_asset_id:
        video = db.get(FacebookVideoAsset, body.video_asset_id)
        if video is None:
            raise NotFoundError("Video", body.video_asset_id)
        if video.released_at is not None:
            raise UnprocessableError("This video was already used and removed from NADIA. Upload it again.")
        thumb = None
        if body.thumbnail_asset_id:
            thumb = db.get(InstagramPublishAsset, body.thumbnail_asset_id)
            if thumb is None:
                raise NotFoundError("Thumbnail", body.thumbnail_asset_id)
        return PostMedia(kind="video", video=video, thumbnail=thumb, title=title)
    if body.image_asset_id:
        return PostMedia(kind="photo")
    return PostMedia(kind="link" if link else "text")


def validate_post(db: Session, body: NewPost, *, now: datetime) -> tuple[str | None, InstagramPublishAsset | None, datetime | None]:
    message = (body.message or "").strip() or None
    if message and len(message) > MAX_MESSAGE:
        raise UnprocessableError(f"The post text is too long (max {MAX_MESSAGE} characters).")
    link = (body.link or "").strip() or None
    if link and (not link.startswith(("https://", "http://")) or len(link) > 2048 or any(c.isspace() for c in link)):
        raise UnprocessableError("The link must be a full web address starting with https://.")
    asset = None
    if body.image_asset_id:
        if link:
            raise UnprocessableError("A post can have a link or a picture, not both.")
        asset = db.get(InstagramPublishAsset, body.image_asset_id)  # tenant-filtered: another workspace's id is 404
        if asset is None:
            raise NotFoundError("Picture", body.image_asset_id)
    if not message and not link and asset is None and not body.photo_asset_ids and not body.video_asset_id:
        raise UnprocessableError("Write some text, or add a link or a picture.")
    scheduled = body.scheduled_at
    if scheduled is not None:
        if scheduled.tzinfo is None:
            scheduled = scheduled.replace(tzinfo=timezone.utc)
        if scheduled < now + SCHEDULE_MIN or scheduled > now + SCHEDULE_MAX:
            raise UnprocessableError("Facebook can schedule a post between 10 minutes and 30 days from now.",
                                     details={"minMinutes": 10, "maxDays": 30})
    return message, asset, scheduled


def create_post(db: Session, client: FacebookClient, cipher: TokenCipher, *, page: FacebookPage, member_id: str, body: NewPost) -> FacebookPost:
    ensure_provider_writes_allowed(db, page.workspace_id, "facebook.create_post")  # DEMO-2, before anything else
    now = utcnow()
    message, asset, scheduled = validate_post(db, body, now=now)
    link = (body.link or "").strip() or None
    media = validate_media(db, body, link=link)
    token = _token(db, cipher, page)
    data: dict[str, str] = {}
    if message:
        data["message"] = message
    if scheduled is not None:
        data["published"] = "false"
        data["scheduled_publish_time"] = str(int(scheduled.timestamp()))
    try:
        with provider_writes(db, page.workspace_id, "facebook.create_post"):
            if media.kind == "video":
                fb_post_id = _send_video(db, client, token, page, data, media)
            elif media.kind == "photos":
                fb_post_id = _send_photos(db, client, token, page, data, media, scheduled=scheduled is not None)
            elif asset is not None:
                db.refresh(asset, ["data"])
                fb_post_id = client.create_photo_post(token, page.page_id, data, asset.data, asset.content_type)
            else:
                if link:
                    data["link"] = link
                fb_post_id = client.create_feed_post(token, page.page_id, data)
    except FacebookError as exc:
        raise _fail(db, page, exc) from None

    post = db.scalar(select(FacebookPost).where(FacebookPost.page_id == page.id, FacebookPost.fb_post_id == fb_post_id))
    if post is None:
        post = FacebookPost(id=f"fbpo_{secrets.token_hex(8)}", workspace_id=page.workspace_id, page_id=page.id, fb_post_id=fb_post_id,
                            status="published")
        db.add(post)
    post.message = message
    post.link_url = link
    post.created_by_member_id = member_id
    post.created_time = post.created_time or now
    post.status = "scheduled" if scheduled else "published"
    post.scheduled_publish_time = scheduled
    post.type = {"video": "added_video", "photos": "added_photos", "photo": "added_photos", "link": "shared_story"}.get(media.kind, "mobile_status_update")
    post.media_kind = media.kind
    post.media = _media_record(media, asset)
    if scheduled is None and media.kind != "video":  # best effort: permalink, picture and timestamps as Facebook stored them
        try:
            sync.apply_post(post, client.post(token, fb_post_id), now=now)
        except FacebookError:
            pass
    db.flush()
    return post


def _media_record(media: PostMedia, asset: InstagramPublishAsset | None) -> dict:
    record: dict = {}
    if asset is not None:
        record["photoAssetIds"] = [asset.id]
    if media.photos:
        record["photoAssetIds"] = [a.id for a in media.photos]
    if media.video is not None:
        record["videoAssetId"] = media.video.id
    if media.thumbnail is not None:
        record["thumbnailAssetId"] = media.thumbnail.id
    if media.title:
        record["title"] = media.title
    return record


def _send_video(db: Session, client: FacebookClient, token: str, page: FacebookPage, data: dict[str, str], media: PostMedia) -> str:
    """A video post: ``POST /<PAGE_ID>/videos`` with ``description`` (not ``message``), ``title`` and the schedule fields
    (developers.facebook.com/docs/graph-api/reference/page/videos/). Returns Meta's video id."""
    assert media.video is not None
    db.refresh(media.video, ["data"])
    if not media.video.data:
        raise UnprocessableError("This video was already used and removed from NADIA. Upload it again.")
    fields = {k: v for k, v in data.items() if k != "message"}
    if data.get("message"):
        fields["description"] = data["message"]
    if media.title:
        fields["title"] = media.title
    thumb = None
    if media.thumbnail is not None:
        db.refresh(media.thumbnail, ["data"])
        thumb = media.thumbnail.data
    return client.create_video_post(token, page.page_id, fields, media.video.data, media.video.content_type, thumb=thumb)


def _send_photos(db: Session, client: FacebookClient, token: str, page: FacebookPage, data: dict[str, str], media: PostMedia, *,
                 scheduled: bool) -> str:
    """A multi-photo post: each photo uploaded with ``published=false`` (``temporary=true`` for a scheduled post), then
    ``attached_media[i]={"media_fbid": …}`` on ``/<PAGE_ID>/feed``; a scheduled one also sends
    ``unpublished_content_type=SCHEDULED`` (developers.facebook.com/docs/graph-api/reference/page/photos/)."""
    fields = dict(data)
    for index, photo in enumerate(media.photos):
        db.refresh(photo, ["data"])
        photo_id = client.upload_unpublished_photo(token, page.page_id, photo.data, photo.content_type, temporary=scheduled)
        fields[f"attached_media[{index}]"] = json.dumps({"media_fbid": photo_id})
    if scheduled:
        fields["unpublished_content_type"] = "SCHEDULED"
    return client.create_feed_post(token, page.page_id, fields)


VIDEO_TYPES = {"video/mp4": "video/mp4", "video/quicktime": "video/quicktime"}


def store_video(db: Session, *, member_id: str | None, data: bytes, declared_type: str | None, max_bytes: int) -> FacebookVideoAsset:
    """A video for a Facebook Page video post (MP4 or MOV, ``FACEBOOK_VIDEO_MAX_MB``)."""
    if not data:
        raise UnprocessableError("The video is empty.")
    if len(data) > max_bytes:
        raise UnprocessableError(f"The video is too large (max {max_bytes // (1024 * 1024)} MB).")
    content_type = VIDEO_TYPES.get((declared_type or "").split(";")[0].strip().lower())
    if content_type is None or data[4:8] != b"ftyp":
        raise UnprocessableError("Upload the video as an MP4 or MOV file.")
    video = FacebookVideoAsset(id=f"fbva_{secrets.token_hex(8)}", content_type=content_type, byte_size=len(data), data=data,
                               created_by_member_id=member_id)
    db.add(video)
    db.flush()
    return video


def reschedule_post(db: Session, client: FacebookClient, cipher: TokenCipher, post: FacebookPost, *, scheduled_at: datetime,
                    message: str | None = None) -> FacebookPost:
    """Move (and optionally re-word) a post that is still scheduled on Facebook: ``POST /<POST_ID>`` with
    ``scheduled_publish_time``. Only posts NADIA made (Meta lets an app update only its own posts); never videos (Meta
    documents no update for a scheduled video)."""
    if post.status != "scheduled":
        raise ConflictError("Only a scheduled post can be moved.", details={"reason": "not_scheduled"})
    if post.created_by_member_id is None:
        raise ConflictError("This post was scheduled outside NADIA; Facebook lets an app change only the posts it made.",
                            details={"reason": "external"})
    if post.media_kind == "video":
        raise ConflictError("Facebook does not offer a way to move a scheduled video. Delete it and schedule it again.",
                            details={"reason": "video"})
    now = utcnow()
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
    if scheduled_at < now + SCHEDULE_MIN or scheduled_at > now + SCHEDULE_MAX:
        raise UnprocessableError("Facebook can schedule a post between 10 minutes and 30 days from now.",
                                 details={"minMinutes": 10, "maxDays": 30})
    text = None
    if message is not None:
        text = message.strip()
        if not text:
            raise UnprocessableError("Write the text of the post.", details={"field": "message"})
        if len(text) > MAX_MESSAGE:
            raise UnprocessableError(f"The post text is too long (max {MAX_MESSAGE} characters).")
    ensure_provider_writes_allowed(db, post.workspace_id, "facebook.edit_post")
    page = conn.usable_page(db, post.page_id)
    token = _token(db, cipher, page)
    try:
        with provider_writes(db, page.workspace_id, "facebook.edit_post"):
            client.reschedule_post(token, post.fb_post_id, int(scheduled_at.timestamp()), text)
    except FacebookError as exc:
        raise _fail(db, page, exc) from None
    post.scheduled_publish_time = scheduled_at
    if text is not None:
        post.message = text
    db.flush()
    return post


def get_post(db: Session, post_id: str) -> FacebookPost:
    post = db.get(FacebookPost, post_id)
    if post is None:
        raise NotFoundError("Facebook post", post_id)
    return post


DELETE_CONFIRMATION = "DELETE"


class PostUsedByAd(ConflictError):
    code = "post_used_by_ad"


def ads_using_post(db: Session, post: FacebookPost, page_fb_id: str | None) -> list[str]:
    """B6: names of stored Meta ads (NADIA's or external) whose creative runs this Page post."""
    from app.models import AdsMetaAd

    raw = post.fb_post_id
    ids = {raw}
    if "_" in raw:
        ids.add(raw.split("_", 1)[1])
    elif page_fb_id:
        ids.add(f"{page_fb_id}_{raw}")
    rows = db.execute(select(AdsMetaAd.ad_name, AdsMetaAd.ad_id).where(
        AdsMetaAd.creative["effective_object_story_id"].astext.in_(ids) | AdsMetaAd.creative["object_story_id"].astext.in_(ids))).all()
    return sorted({(name or ad_id) for name, ad_id in rows})


def delete_post(db: Session, client: FacebookClient, cipher: TokenCipher, post: FacebookPost, *, confirm_text: str | None = None) -> FacebookPost:
    """B6: a post any ad uses is never deleted (it would break the ad); a post NADIA did not create needs the workspace's
    external-campaign setting ``full`` and the typed confirmation ``DELETE``."""
    if post.status == "deleted":
        return post
    ensure_provider_writes_allowed(db, post.workspace_id, "facebook.delete_post")
    page = conn.usable_page(db, post.page_id)
    used_by = ads_using_post(db, post, page.page_id)
    if used_by:
        raise PostUsedByAd("This post is used by an ad, so deleting it would break the ad: " + ", ".join(used_by[:10]) +
                           ". Stop or change the ad in Ads Manager first. Nothing was deleted.", details={"ads": used_by[:50]})
    if post.created_by_member_id is None:
        from app.services.ads.write_policy import external_control

        if external_control(db, post.workspace_id) != "full":
            raise ConflictError("This post was not created in NADIA. Deleting it needs the Owner setting that allows NADIA to fully "
                                "manage content created outside NADIA. Nothing was deleted.", details={"reason": "external_not_allowed"})
        if (confirm_text or "").strip() != DELETE_CONFIRMATION:
            raise UnprocessableError(f"This post was not created in NADIA: type {DELETE_CONFIRMATION} to confirm deleting it.",
                                     details={"field": "confirm", "required": DELETE_CONFIRMATION})
    token = _token(db, cipher, page)
    try:
        with provider_writes(db, page.workspace_id, "facebook.delete_post"):
            client.delete_object(token, post.fb_post_id)
    except FacebookError as exc:
        if exc.kind != "not_found":  # already gone on Facebook: just record it
            raise _fail(db, page, exc) from None
    post.status = "deleted"
    sync.purge_post(db, post)
    db.flush()
    return post


def edit_post(db: Session, client: FacebookClient, cipher: TokenCipher, post: FacebookPost, message: str) -> FacebookPost:
    """P1-21c: change a published post's text. The stored text changes only after Meta confirms; a post made outside NADIA
    follows the Owner's external-content setting (``full``), like deleting it."""
    if post.status != "published":
        raise ConflictError("Only a published post can be edited.", details={"reason": "not_published"})
    message = message.strip()
    if not message:
        raise UnprocessableError("Write the new text of the post.", details={"field": "message"})
    ensure_provider_writes_allowed(db, post.workspace_id, "facebook.edit_post")
    page = conn.usable_page(db, post.page_id)
    if post.created_by_member_id is None:
        from app.services.ads.write_policy import external_control

        if external_control(db, post.workspace_id) != "full":
            raise ConflictError("This post was not created in NADIA. Editing it needs the Owner setting that allows NADIA to fully "
                                "manage content created outside NADIA. Nothing was changed.", details={"reason": "external_not_allowed"})
    token = _token(db, cipher, page)
    try:
        with provider_writes(db, page.workspace_id, "facebook.edit_post"):
            client.edit_post_message(token, post.fb_post_id, message)
    except FacebookError as exc:
        raise _fail(db, page, exc) from None
    post.message = message
    db.flush()
    return post


def refresh_post(db: Session, client: FacebookClient, cipher: TokenCipher, post: FacebookPost) -> FacebookPost:
    """On-demand sync of one post: fields, insights and comments."""
    page = conn.usable_page(db, post.page_id)
    token = _token(db, cipher, page)
    now = utcnow()
    try:
        data = client.post(token, post.fb_post_id)
    except FacebookError as exc:
        if exc.kind == "not_found":
            post.status = "deleted"
            sync.purge_post(db, post)
            db.flush()
            return post
        raise _fail(db, page, exc) from None
    sync.apply_post(post, data, now=now)
    try:
        if post.status == "published":
            metrics = sync.resolve_metrics(client, token, post.fb_post_id, sync.POST_METRICS, period="lifetime")
            sync.refresh_post_insights(client, token, post, metrics)
            sync.sync_comments(db, client, token, page, post)
    except FacebookError as exc:
        if exc.kind != "permission_denied":
            raise _fail(db, page, exc) from None
    db.flush()
    return post


# ------------------------------------------------------------------------------------ comments
def get_comment(db: Session, comment_id: str) -> FacebookComment:
    comment = db.get(FacebookComment, comment_id)
    if comment is None:
        raise NotFoundError("Facebook comment", comment_id)
    return comment


def reply(db: Session, client: FacebookClient, cipher: TokenCipher, comment: FacebookComment, message: str) -> FacebookComment:
    text = (message or "").strip()
    if not text:
        raise UnprocessableError("Write a reply first.")
    if len(text) > MAX_COMMENT:
        raise UnprocessableError(f"The reply is too long (max {MAX_COMMENT} characters).")
    ensure_provider_writes_allowed(db, comment.workspace_id, "facebook.reply_to_comment")
    page = conn.usable_page(db, comment.page_id)
    token = _token(db, cipher, page)
    try:
        with provider_writes(db, page.workspace_id, "facebook.reply_to_comment"):
            reply_id = client.reply_to_comment(token, comment.fb_comment_id, text)
    except FacebookError as exc:
        raise _fail(db, page, exc) from None
    now = utcnow()
    comment.replied_by_page = True
    comment.our_reply_id = reply_id
    if db.scalar(select(FacebookComment.id).where(FacebookComment.page_id == page.id, FacebookComment.fb_comment_id == reply_id)) is None:
        db.add(FacebookComment(id=f"fbcm_{secrets.token_hex(8)}", workspace_id=page.workspace_id, page_id=page.id, post_id=comment.post_id,
                               fb_comment_id=reply_id, parent_id=comment.parent_id or comment.fb_comment_id, author_name=page.name,
                               from_page=True, message=text, created_time=now, like_count=None, is_hidden=False, replied_by_page=False))
    db.flush()
    return comment


def set_hidden(db: Session, client: FacebookClient, cipher: TokenCipher, comment: FacebookComment, hidden: bool) -> FacebookComment:
    ensure_provider_writes_allowed(db, comment.workspace_id, "facebook.set_comment_hidden")
    page = conn.usable_page(db, comment.page_id)
    token = _token(db, cipher, page)
    try:
        with provider_writes(db, page.workspace_id, "facebook.set_comment_hidden"):
            client.set_comment_hidden(token, comment.fb_comment_id, hidden)
    except FacebookError as exc:
        raise _fail(db, page, exc) from None
    comment.is_hidden = hidden
    db.flush()
    return comment


def delete_comment(db: Session, client: FacebookClient, cipher: TokenCipher, comment: FacebookComment) -> None:
    ensure_provider_writes_allowed(db, comment.workspace_id, "facebook.delete_comment")
    page = conn.usable_page(db, comment.page_id)
    token = _token(db, cipher, page)
    try:
        with provider_writes(db, page.workspace_id, "facebook.delete_comment"):
            client.delete_object(token, comment.fb_comment_id)
    except FacebookError as exc:
        if exc.kind != "not_found":
            raise _fail(db, page, exc) from None
    db.execute(delete(FacebookComment).where(FacebookComment.page_id == page.id, FacebookComment.parent_id == comment.fb_comment_id))
    if comment.from_page and comment.parent_id:  # our own reply removed: the parent may be unreplied again
        parent = db.scalar(select(FacebookComment).where(FacebookComment.page_id == page.id, FacebookComment.fb_comment_id == comment.parent_id))
        if parent is not None and parent.our_reply_id == comment.fb_comment_id:
            other = db.scalar(select(FacebookComment.fb_comment_id).where(
                FacebookComment.page_id == page.id, FacebookComment.parent_id == comment.parent_id, FacebookComment.from_page.is_(True),
                FacebookComment.id != comment.id).limit(1))
            parent.our_reply_id = other
            parent.replied_by_page = other is not None
    db.delete(comment)
    db.flush()
