""""Preview on Meta": Meta's own previews of a draft **before** it is published.

How (Marketing API ad-account generatepreviews reference,
https://developers.facebook.com/docs/marketing-api/reference/ad-account/generatepreviews/, checked 2026-12-31):
``GET /act_X/generatepreviews`` with the required ``creative`` (an AdCreative spec) and ``ad_format``; the answer is
``{data: [{body}]}`` where ``body`` is HTML holding an iframe that is valid for 24 hours. A creative spec can only name
media that is already in the ad account, so NADIA first uploads the draft's pictures (``/adimages``) and videos
(``/advideos``, waiting for Meta's processing) and remembers each image hash / video id with the file's checksum in the
draft. Publishing reuses them (no second upload) while the file is unchanged.

Rules:
- ``ads:manage`` only (route), demo workspaces and the server's read-only mode are refused, and the write policy is
  asked with the action ``upload_media`` (target always ``nadia``: nothing but the ad account's media library changes).
- Every press is audited ("Ad Studio: previewed on Meta"), with what was uploaded and what was reused. No token, no PII.
- Meta's HTML never reaches the browser: only an iframe ``src`` that passes :func:`previews.safe_src` (https, configured
  origin, documented path) is returned, framed with the same sandbox as published-ad previews.
- A lead-form draft has no Instant Form on Meta before publishing (the form is created at publish), so its preview
  button carries the website link instead of the form. Not verified live: whether Meta renders Story / Reels previews of
  every creative shape here, and whether the iframe renders inside this sandbox (Kind M checks).
"""

from __future__ import annotations

import copy as copy_mod
import logging

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError, ConflictError, UnprocessableError
from app.models import AdsStudioDraft
from app.services.audit import record_user_change
from app.services.demo_policy import provider_writes

from . import formats, previews, rules
from . import media as media_store
from .meta import MetaPublishError, MetaStudioClient

logger = logging.getLogger(__name__)

PLACEMENTS = (("facebook", "feed"), ("instagram", "feed"), ("facebook", "story"), ("instagram", "story"),
              ("facebook", "reels"), ("instagram", "reels"))
LEAD_FORM_NOTE = "The form opens from the button once the ad is published; this preview links the button to your website."


def _creatives(draft: AdsStudioDraft) -> dict[int, dict]:
    body = draft.payload or {}
    out = {1: copy_mod.deepcopy(body["ad_creative"]["object_story_spec"])}
    for extra in body.get("ads") or []:
        out[int(extra["position"])] = copy_mod.deepcopy(extra["ad_creative"]["object_story_spec"])
    return out


def _strip_lead_form(spec: dict, link: str) -> None:
    """Before publishing there is no Instant Form on Meta: point every call-to-action at the website link instead."""
    def fix(node: dict | None) -> None:
        if isinstance(node, dict) and isinstance(node.get("value"), dict) and "lead_gen_form_id" in node["value"]:
            node["value"] = {"link": link}

    link_data = spec.get("link_data") or {}
    fix(link_data.get("call_to_action"))
    for child in link_data.get("child_attachments") or []:
        fix(child.get("call_to_action"))
    fix((spec.get("video_data") or {}).get("call_to_action"))


def _ready_spec(spec: dict, position: int, refs: dict[str, str], *, page_id: str | None, instagram_user_id: str | None,
                link: str, lead_form: bool) -> dict:
    if formats.placeholders_in(spec):
        spec = formats.fill_media(spec, refs)
    else:
        link_data = spec.get("link_data") or {}
        image_hash = refs.get(f"{position}:image") or refs.get("1:image")
        if image_hash:
            link_data["image_hash"] = image_hash
        else:
            link_data.pop("image_hash", None)
    if page_id:
        spec["page_id"] = page_id
    if instagram_user_id:
        spec["instagram_user_id"] = instagram_user_id
    if lead_form:
        _strip_lead_form(spec, link)
    return spec


def _one(client: MetaStudioClient, settings: Settings, spec: dict, platform: str, fmt: str) -> dict:
    code = previews.ad_format(platform, fmt)
    base = {"platform": platform, "format": fmt, "adFormat": code, "sandbox": previews.SANDBOX,
            "origins": list(settings.meta_ads_preview_origins)}
    try:
        data = client.generate_preview({"object_story_spec": spec}, code)
    except MetaPublishError as exc:
        return {**base, "source": "unavailable", "label": previews.NOT_META, "src": None, "reason": "meta_error", "note": exc.safe_message}
    rows = [r for r in (data or {}).get("data") or [] if isinstance(r, dict)]
    src = previews.safe_src(rows[0].get("body") if rows else None, settings.meta_ads_preview_origins)
    if src is None:
        return {**base, "source": "unavailable", "label": previews.NOT_META, "src": None, "reason": "unexpected_preview",
                "note": "Meta's answer was not a preview NADIA can show safely, so none is shown."}
    return {**base, "source": "meta", "label": "Meta preview", "src": src, "reason": None,
            "note": "Rendered by Meta before publishing; the preview link is valid for 24 hours."}


def preview_on_meta(db: Session, settings: Settings, draft_id: str, *, position: int = 1, transport=None, actor=None) -> dict:
    from app.services.ads import controls, write_policy
    from app.services.ads import sync as ads_sync
    from app.services.facebook import business

    from . import service as studio

    actor = actor or controls.Actor(None)
    draft = controls._draft(db, draft_id, lock=True, image=True)
    if draft.mode != "dry_run":
        raise ConflictError("This draft is already on Meta: its previews are on the Preview card.")
    copies = studio.ad_copies(draft)
    if not 1 <= position <= len(copies):
        raise UnprocessableError(f"This draft has no ad {position}.", details={"field": "position"})
    if draft.image_content_type is None and formats.format_of(draft.copy) == "image":
        raise UnprocessableError("Add a picture before previewing on Meta.")
    missing = studio.media_missing(db, draft)
    if missing:
        raise UnprocessableError("Finish the ad's media first: " + " ".join(missing), details={"missing": missing})
    snapshot = controls.credential_snapshot(db, settings, draft)
    if snapshot.get("kind") is None or snapshot.get("kind") == "instagram":
        raise studio.StudioNotConfiguredError("Connect the Facebook business with an ad account (or set the server's Meta Ads "
                                              "settings) to preview on Meta.", details={"missing": studio.publish_missing(settings)})
    write_policy.authorize_ad_write(db, workspace_id=draft.workspace_id, action="upload_media", target="nadia",
                                    credential_kind=snapshot.get("kind"), ad_account_id=snapshot.get("ad_account_id"),
                                    member_id=actor.member_id, initiated_by=actor.initiated_by)
    scoped = ads_sync.credentials(db, settings, draft.workspace_id, lock=True, publish=True, ad_account_id=draft.ad_account_id)
    row = business.connection(db, draft.workspace_id)
    client = studio._business_client(db, scoped, row, transport) if row is not None else studio._client(scoped, transport)
    destination = studio.destination_of(draft)
    lead_form = destination.get("type") == "lead_form"
    link = destination.get("url") or rules.DEFAULT_DESTINATION_URL
    instagram_user_id = None
    if row is not None:
        try:
            instagram_user_id = studio._business_instagram_actor(db, scoped, draft, transport)
        except ApiError as exc:  # Instagram placements then show Meta's own error; Facebook ones still render
            logger.info("preview on Meta without an Instagram identity: %s", exc.message)
    studio._rebuild_payload(draft, scoped)
    uploader = media_store.Uploader(db, draft, client.account)
    items: list[dict] = []
    with client, provider_writes(db, draft.workspace_id, "ads.upload_media"):
        specs = _creatives(draft)
        spec = specs[position]
        needed = sorted(set(formats.placeholders_in(spec)))
        singles: dict[int, tuple[bytes, str]] = {}
        if not needed:
            extra = studio.extra_images_of(db, draft)
            if position in extra:
                singles[position] = extra[position]
            elif draft.image and formats.format_of(draft.copy) == "image":
                singles[1] = (draft.image, draft.image_content_type or "image/jpeg")
        try:
            uploader.all_for(client, needed, single_images=singles)
        except MetaPublishError as exc:
            _audit(db, draft, actor, uploader, position, ok=False, note=exc.safe_message)
            db.commit()  # what did upload stays remembered (reused next time)
            raise controls._meta_error(exc) from None
        ready = _ready_spec(spec, position, uploader.refs, page_id=client.cfg.page_id, instagram_user_id=instagram_user_id,
                            link=str(link or ""), lead_form=lead_form)
        platforms = {"facebook": ("facebook",), "instagram": ("instagram",)}.get(draft.platform or "both", ("facebook", "instagram"))
        for platform, fmt in PLACEMENTS:
            if platform in platforms:
                items.append(_one(client, settings, ready, platform, fmt))
    shown = sum(1 for i in items if i["source"] == "meta")
    _audit(db, draft, actor, uploader, position, ok=True, note=f"{shown} of {len(items)} placements rendered by Meta.")
    note = "Rendered by Meta before publishing. Pictures and videos were uploaded to your ad account and are reused when you publish."
    if lead_form:
        note += " " + LEAD_FORM_NOTE
    return {"previews": items, "uploaded": uploader.uploaded, "reused": uploader.reused, "note": note}


def _audit(db: Session, draft: AdsStudioDraft, actor, uploader: media_store.Uploader, position: int, *, ok: bool, note: str) -> None:
    record_user_change(
        db, category="campaigns", kind="Ad Updated", icon="campaign",
        title="Ad Studio: previewed on Meta" if ok else "Ad Studio: preview on Meta failed",
        summary=f"Draft {draft.id}, ad {position}: {len(uploader.uploaded)} file(s) uploaded to the ad account, "
                f"{len(uploader.reused)} reused. {note}",
        target_label=draft.id, target_to="/ads/studio", module="Ads",
        payload={"draftId": draft.id, "position": position, "action": "upload_media", "uploaded": uploader.uploaded,
                 "reused": uploader.reused, "ok": ok, "initiatedBy": getattr(actor, "initiated_by", "member")},
        narrative_suffix="Only the ad account's media library changed: no campaign, ad set or ad was created.")
