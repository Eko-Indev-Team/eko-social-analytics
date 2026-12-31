"""The website link NADIA adds as the first comment of a post, with source tags the Kiosk website keeps.

The Kiosk website keeps ``utm_source``, ``utm_medium``, ``utm_campaign``, ``utm_content`` and ``placement`` through its
application form (it drops ``utm_term``), so a sign-up from the link says which platform and which post it came from:

    https://kiosk.eko.in/?utm_source=facebook&utm_medium=organic&utm_campaign=nadia_post&utm_content=fbpo_…&placement=facebook_organic

``utm_medium=organic`` and a ``placement`` ending in ``_organic`` mark it as a NADIA post, never a paid ad
(``services/lead_attribution.py`` and ``services/ads/platform_split.py`` read them that way).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.orm import Session

from app.core.errors import UnprocessableError

LINK_TOKEN = "{link}"
DEFAULT_COMMENT = "Want to run your own Eko Kiosk and serve people in your area? Apply here: {link}"
MAX_COMMENT = 1000
CAMPAIGN = "nadia_post"
ORGANIC_MEDIUM = "organic"
PLACEMENTS = {"facebook": "facebook_organic", "instagram": "instagram_organic"}
TAG_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "placement")


def tracking_link(base: str, platform: str, post_ref: str) -> str:
    """``base`` with the five source tags for one post (any tags already in ``base`` are replaced; other keys stay)."""
    parts = urlsplit(base.strip() or "https://kiosk.eko.in/")
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in TAG_KEYS]
    tags = [("utm_source", platform), ("utm_medium", ORGANIC_MEDIUM), ("utm_campaign", CAMPAIGN), ("utm_content", post_ref),
            ("placement", PLACEMENTS[platform])]
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(kept + tags), parts.fragment))


def render(message: str, link: str) -> str:
    """The comment as posted: ``{link}`` replaced by the tracked link (added at the end when the text has no ``{link}``)."""
    text = message.strip()
    return text.replace(LINK_TOKEN, link) if LINK_TOKEN in text else f"{text} {link}".strip()


def clean_comment(db: Session, raw: Any) -> str:
    """The comment text a person or agent set, checked: not empty, not too long, and no compliance ``block``."""
    from app.agents.compliance_rules import check_content, workspace_rules

    text = str(raw or "").strip() or DEFAULT_COMMENT
    if len(text) > MAX_COMMENT:
        raise UnprocessableError(f"The comment is too long (max {MAX_COMMENT} characters).", details={"field": "firstComment"})
    findings = check_content(text.replace(LINK_TOKEN, ""), {"channel": "post"}, workspace_rules(db))
    blocks = [f for f in findings if f["severity"] == "block"]
    if blocks:
        raise UnprocessableError("The first comment breaks a compliance rule: " + "; ".join(f["message"] for f in blocks),
                                 details={"field": "firstComment", "findings": blocks})
    return text
