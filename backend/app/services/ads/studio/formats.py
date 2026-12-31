"""Ad formats: single picture (the original Ad Studio ad), single video with a thumbnail, and carousel (2–10 cards).

The format of each ad lives in its copy (``copy["format"]`` for ad 1, ``copy["extra_ads"][i]["format"]`` for ads 2–4);
a carousel's cards in ``copy["cards"]`` (``key``, ``headline``, ``description``, ``link``) with
``multi_share_optimized`` and ``end_card``. The videos and pictures of video / carousel ads are ``ads_studio_media`` rows
named by slot (``video``, ``thumbnail``, ``card-<key>``, ``card-<key>-video``). The payload holds a placeholder for each
one (``<meta media: ad N slot>``) which publish replaces with the Meta image hash / video id it uploaded.

Meta's documented contract (read 2026-12-31; none of it verified against live Meta yet):
- Video creative: ``object_story_spec.video_data`` with ``video_id``, ``image_hash`` or ``image_url`` (the thumbnail),
  ``title``, ``message``, ``link_description`` and ``call_to_action`` (value ``link`` or ``lead_gen_form_id``).
  https://developers.facebook.com/docs/marketing-api/reference/ad-creative-video-data/
  That page does not say a thumbnail is required; NADIA requires one so the ad never shows a random frame.
- Carousel: ``link_data.child_attachments``, "A 2-5 element array … If multi_share_optimized is set to true, this array
  could have up to 10 objects"; ``multi_share_optimized`` (default true) and ``multi_share_end_card`` (false removes the
  end card); ``message`` is required. Instagram shows only the first 5 cards.
  https://developers.facebook.com/docs/marketing-api/reference/ad-creative-link-data/
- A card: ``link``, ``name``, ``description``, ``image_hash`` or ``picture`` (Instagram requires one of them),
  ``video_id`` ("Not supported for Instagram ads") and ``call_to_action`` whose link must match the card's.
  https://developers.facebook.com/docs/marketing-api/reference/ad-creative-link-data-child-attachment/
- Video file (Meta Ads Guide, Facebook Feed video): MP4, MOV or GIF, 1 second to 241 minutes, at most 4 GB.
  https://www.facebook.com/business/ads-guide/update/video  NADIA accepts MP4 and MOV up to ``media.MAX_VIDEO_BYTES``.
- Lead-form carousel and video CTAs (``lead_gen_form_id`` on each card / on ``video_data``) follow Meta's lead ads guide
  examples; not verified live.
"""

from __future__ import annotations

import re
from typing import Any

from . import rules

FORMATS = ("image", "video", "carousel")
MIN_CARDS, MAX_CARDS = 2, 10
MAX_CARDS_UNOPTIMIZED = 5  # Meta: 2–5 cards unless multi_share_optimized is true (then up to 10)
INSTAGRAM_VISIBLE_CARDS = 5
CARD_HEADLINE_MAX = 120  # same limits as a single picture ad's headline / description (schema AdCopyIn)
CARD_DESCRIPTION_MAX = 200
CARD_KEY = re.compile(r"^[a-z0-9]{4,12}$")
SLOT = re.compile(r"^(video|thumbnail|card-[a-z0-9]{4,12}(-video)?)$")
_PLACEHOLDER = re.compile(r"^<meta media: ad ([1-4]) ([a-z0-9-]+)>$")


class FormatError(ValueError):
    """A format / card problem, in plain words (raised as 422 by the service)."""


def placeholder(position: int, slot: str) -> str:
    return f"<meta media: ad {int(position)} {slot}>"


def parse_placeholder(value: Any) -> tuple[int, str] | None:
    if not isinstance(value, str):
        return None
    m = _PLACEHOLDER.match(value)
    return (int(m.group(1)), m.group(2)) if m else None


def format_of(copy: dict | None) -> str:
    value = (copy or {}).get("format") or "image"
    return value if value in FORMATS else "image"


def card_slot(key: str, video: bool = False) -> str:
    return f"card-{key}-video" if video else f"card-{key}"


# ------------------------------------------------------------------------------------------------ normalize + validate
def normalize(raw: dict, *, platform: str = "both") -> dict:
    """The format fields of one ad's copy, checked (raises :class:`FormatError`). Returns only the format keys."""
    from .payload import normalize_url

    fmt = raw.get("format") or "image"
    if fmt not in FORMATS:
        raise FormatError("Choose single image, single video or carousel.")
    out: dict = {"format": fmt}
    if fmt != "carousel":
        return out
    cards_in = list(raw.get("cards") or [])
    if not MIN_CARDS <= len(cards_in) <= MAX_CARDS:
        raise FormatError(f"A carousel needs {MIN_CARDS} to {MAX_CARDS} cards.")
    optimized = bool(raw.get("multi_share_optimized", True))
    if len(cards_in) > MAX_CARDS_UNOPTIMIZED and not optimized:
        raise FormatError(f"More than {MAX_CARDS_UNOPTIMIZED} cards needs “Let Meta order the cards” (Meta's rule).")
    cards, seen = [], set()
    for index, card in enumerate(cards_in, start=1):
        key = str(card.get("key") or "")
        if not CARD_KEY.match(key) or key in seen:
            raise FormatError(f"Card {index} has no valid id. Remove it and add it again.")
        seen.add(key)
        headline = " ".join(str(card.get("headline") or "").split())
        description = " ".join(str(card.get("description") or "").split())
        if not headline:
            raise FormatError(f"Card {index} needs a headline.")
        if len(headline) > CARD_HEADLINE_MAX:
            raise FormatError(f"Card {index}: the headline is longer than {CARD_HEADLINE_MAX} characters.")
        if len(description) > CARD_DESCRIPTION_MAX:
            raise FormatError(f"Card {index}: the description is longer than {CARD_DESCRIPTION_MAX} characters.")
        link = None
        if (card.get("link") or "").strip():
            try:
                link = normalize_url(card.get("link"))
            except ValueError as exc:
                raise FormatError(f"Card {index}: {exc}") from None
        cards.append({"key": key, "headline": headline, "description": description, "link": link})
    out.update(cards=cards, multi_share_optimized=optimized, end_card=bool(raw.get("end_card", True)))
    return out


def violations(copy: dict) -> list[str]:
    """The locked creative rules applied to every card's text (banned wording), like the ad's own copy."""
    found = sorted({p for card in copy.get("cards") or [] for t in (card.get("headline"), card.get("description"))
                    for p in rules.banned_phrases_in(t)})
    return [f"“{phrase}” wording is not allowed on a carousel card (eligibility-check messaging is banned)." for phrase in found]


def slots_needed(copy: dict) -> list[str]:
    """The media slots this ad's format must have before it can be published."""
    fmt = format_of(copy)
    if fmt == "video":
        return ["video", "thumbnail"]
    if fmt == "carousel":
        return [card_slot(c["key"]) for c in copy.get("cards") or []]
    return []


def slots_allowed(copy: dict) -> set[str]:
    fmt = format_of(copy)
    if fmt == "video":
        return {"video", "thumbnail"}
    if fmt == "carousel":
        return {s for c in copy.get("cards") or [] for s in (card_slot(c["key"]), card_slot(c["key"], True))}
    return set()


def slot_kind(slot: str) -> str:
    return "video" if slot == "video" or slot.endswith("-video") else "image"


def missing(ads: list[tuple[int, dict]], present: set[tuple[int, str]], *, ad1_image: bool, extra_images: set[int],
            platform: str) -> list[str]:
    """Plain-words list of what is still missing before publish, per ad (empty = ready)."""
    out: list[str] = []
    for position, copy in ads:
        fmt = format_of(copy)
        label = f"Ad {position}" if len(ads) > 1 else "The ad"
        if fmt == "image":
            if position == 1 and not ad1_image:
                out.append(f"{label}: add a picture.")
            elif position > 1 and position not in extra_images and not (ad1_image and format_of(ads[0][1]) == "image"):
                out.append(f"{label}: add a picture (ad 1 has no picture to share).")
            continue
        if fmt == "video":
            if (position, "video") not in present:
                out.append(f"{label}: upload the video.")
            if (position, "thumbnail") not in present:
                out.append(f"{label}: choose a thumbnail for the video.")
            continue
        cards = copy.get("cards") or []
        for index, card in enumerate(cards, start=1):
            if (position, card_slot(card["key"])) not in present:
                out.append(f"{label}: card {index} needs a picture.")
            if platform != "facebook" and (position, card_slot(card["key"], True)) in present:
                out.append(f"{label}: card {index} has a video, which Meta does not support on Instagram. Remove it or run on Facebook only.")
    return out


# ------------------------------------------------------------------------------------------------ payload
def shape(spec: dict, copy: dict, position: int, *, link: str, is_lead_form: bool) -> None:
    """Turn a single-picture ``object_story_spec`` (``link_data``) into this ad's format, in place. Single image: untouched."""
    from . import leadform

    fmt = format_of(copy)
    if fmt == "image":
        return
    base = spec.get("link_data") or {}
    cta_type = (base.get("call_to_action") or {}).get("type") or copy.get("cta")
    lead_value = {"lead_gen_form_id": leadform.PLACEHOLDER_FORM_ID}
    if fmt == "video":
        spec.pop("link_data", None)
        value = {**lead_value, "link": leadform.LEAD_AD_LINK} if is_lead_form else {"link": link}
        spec["video_data"] = {
            "video_id": placeholder(position, "video"),
            "image_hash": placeholder(position, "thumbnail"),
            "title": copy.get("headline") or "",
            "message": copy.get("primary_text") or "",
            "link_description": copy.get("description") or "",
            "call_to_action": {"type": cta_type, "value": value},
        }
        return
    cards = []
    for card in copy.get("cards") or []:
        card_link = leadform.LEAD_AD_LINK if is_lead_form else (card.get("link") or link)
        child: dict = {"link": card_link, "name": card["headline"], "description": card.get("description") or "",
                       "image_hash": placeholder(position, card_slot(card["key"])),
                       "call_to_action": {"type": cta_type, "value": dict(lead_value) if is_lead_form else {"link": card_link}}}
        if card.get("has_video"):
            child["video_id"] = placeholder(position, card_slot(card["key"], True))
        cards.append(child)
    spec["link_data"] = {
        "message": copy.get("primary_text") or "",
        "link": leadform.LEAD_AD_LINK if is_lead_form else link,
        "child_attachments": cards,
        "multi_share_optimized": bool(copy.get("multi_share_optimized", True)),
        "multi_share_end_card": bool(copy.get("end_card", True)),
        "call_to_action": base.get("call_to_action") or {"type": cta_type},
    }


def shape_body(body: dict, copy: dict, extra_ads: list[dict] | None, *, link: str, is_lead_form: bool) -> None:
    """Apply each ad's format to ad 1's creative and the extra ads' creatives. Adds ``review.formats`` only when an ad is
    not a single picture, so single-picture payloads stay exactly as before."""
    shape(body["ad_creative"]["object_story_spec"], copy, 1, link=link, is_lead_form=is_lead_form)
    by_position = {int(a["position"]): a for a in extra_ads or []}
    for item in body.get("ads") or []:
        extra = by_position.get(int(item["position"]))
        if extra is not None:
            shape(item["ad_creative"]["object_story_spec"], extra, int(item["position"]), link=link, is_lead_form=is_lead_form)
            if format_of(extra) != "image":
                item["image"] = format_of(extra)
    formats = [(1, format_of(copy))] + [(int(a["position"]), format_of(a)) for a in extra_ads or []]
    if any(f != "image" for _, f in formats):
        body["review"]["formats"] = [{"position": p, "format": f} for p, f in formats]
        if format_of(copy) != "image":
            body["ad_image"] = {"upload": None}
        if any(f == "carousel" for _, f in formats):
            body["review"]["carousel_note"] = (f"Instagram shows only the first {INSTAGRAM_VISIBLE_CARDS} carousel cards; "
                                               "Meta may reorder cards when “Let Meta order the cards” is on.")


def fill_media(node: Any, refs: dict[str, str]) -> Any:
    """Replace every media placeholder in a creative with its Meta ref (``refs["N:slot"]``). Raises KeyError naming the
    slot when one was not uploaded."""
    if isinstance(node, dict):
        return {k: fill_media(v, refs) for k, v in node.items()}
    if isinstance(node, list):
        return [fill_media(v, refs) for v in node]
    parsed = parse_placeholder(node)
    if parsed is None:
        return node
    key = f"{parsed[0]}:{parsed[1]}"
    if key not in refs:
        raise KeyError(key)
    return refs[key]


def placeholders_in(node: Any) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    if isinstance(node, dict):
        for v in node.values():
            found.extend(placeholders_in(v))
    elif isinstance(node, list):
        for v in node:
            found.extend(placeholders_in(v))
    elif (parsed := parse_placeholder(node)) is not None:
        found.append(parsed)
    return found


def set_lead_form(spec: dict, form_id: str) -> None:
    """Put the Instant Form id on every call-to-action of a creative (picture, video or each carousel card)."""
    link_data = spec.get("link_data")
    if link_data is not None:
        if "child_attachments" in link_data:
            for child in link_data["child_attachments"]:
                child.setdefault("call_to_action", {}).setdefault("value", {})["lead_gen_form_id"] = form_id
            link_data.setdefault("call_to_action", {})["value"] = {"lead_gen_form_id": form_id}
        else:
            link_data["call_to_action"]["value"] = {"lead_gen_form_id": form_id}
    video = spec.get("video_data")
    if video is not None:
        video.setdefault("call_to_action", {}).setdefault("value", {})["lead_gen_form_id"] = form_id
