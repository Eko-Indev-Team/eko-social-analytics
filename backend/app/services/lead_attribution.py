"""Which ad platform a lead came from (Facebook or Instagram), from the evidence the lead carries.

The Leads page has two kinds of tab: **Facebook / Instagram = the ad platform** that brought the person, **Kiosk form =
where they applied**. A Kiosk Application Form applicant who clicked a Meta ad is therefore in the Kiosk form tab *and*
in the Facebook or Instagram tab.

Evidence, most to least exact:

* ``exact`` — Meta itself said it: a lead-form lead's ``platform`` (``fb`` / ``ig``), a ``placement`` filled in by Meta's
  ``{{placement}}`` URL parameter (``Facebook_Mobile_Feed``, ``Instagram_Stories`` …), or ``utm_term`` (our Kiosk links) /
  ``utm_source`` filled in by
  Meta's ``{{site_source_name}}`` URL parameter (``fb`` Facebook, ``ig`` Instagram, ``msg`` Messenger, ``an`` Audience
  Network, ``th`` Threads).
* ``tagged`` — a hand-typed tag in the ad's link (``utm_source=facebook`` / ``instagram``). Meta does not change a typed
  tag per placement, so an ad tagged "facebook" that also ran on Instagram still says "facebook".
* ``unrecorded`` — certainly a Meta ad, but the platform was not recorded: Facebook's click id (``fbclid``) on the link,
  a Bank Sakhi lead (Bank Sakhi is the Facebook Page the Facebook *and* Instagram ads run from), or a Meta lead-form lead
  whose platform Meta did not report. Counted under **Facebook** (owner's decision, 2026-12-24: the ads run from the
  Bank Sakhi Facebook Page) and labelled "Facebook or Instagram (not recorded)".
* ``organic`` — NADIA's own Instagram leads (comments, DMs, bio link), and Kiosk website sign-ups from the link NADIA
  adds as the first comment of a Facebook or Instagram post (``utm_medium=organic``, ``placement=facebook_organic`` /
  ``instagram_organic``; ``services/post_calendar/links.py``): that platform, not an ad.
* ``none`` — no Meta evidence (Google Ads, WhatsApp, untagged visits …): only in All and Kiosk form.

Messenger and Audience Network count under Facebook and Threads under Instagram, as in the ad-spend split
(``services/ads/platform_split.py``). Pure functions, no database access; nothing here reads or returns PII.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

Placement = Literal["facebook", "instagram", "messenger", "audience_network", "threads"]
Certainty = Literal["exact", "tagged", "unrecorded", "organic", "none"]
Tab = Literal["facebook", "instagram"]

# Meta's {{site_source_name}} values.
SITE_SOURCE: dict[str, Placement] = {"fb": "facebook", "ig": "instagram", "msg": "messenger", "an": "audience_network", "th": "threads"}
# Hand-typed utm_source values that name a platform.
TAGGED_SOURCE: dict[str, Placement] = {"facebook": "facebook", "facebook ads": "facebook", "instagram": "instagram",
                                       "instagram ads": "instagram", "messenger": "messenger", "threads": "threads"}
# Hand-typed values that say "Meta" without a platform.
META_WORDS = ("meta", "meta ads", "facebook and instagram", "fb ig", "fbig")
TAB_OF: dict[Placement, Tab] = {"facebook": "facebook", "messenger": "facebook", "audience_network": "facebook",
                                "instagram": "instagram", "threads": "instagram"}
PLACEMENT_LABEL: dict[Placement, str] = {"facebook": "Facebook", "instagram": "Instagram", "messenger": "Messenger",
                                         "audience_network": "Audience Network", "threads": "Threads"}
# Non-Meta sources, by a word in utm_source.
CHANNELS = (("google", "Google Ads"), ("whatsapp", "WhatsApp"), ("chatgpt", "ChatGPT"), ("youtube", "YouTube"),
            ("autogmap", "WhatsApp outreach"), ("sms", "SMS"), ("email", "Email"))
SAKHI = re.compile(r"bank\s*-?_?sakhi|banksakhi", re.IGNORECASE)
NUMERIC = re.compile(r"^\d{6,}$")


@dataclass(frozen=True)
class Attribution:
    certainty: Certainty
    placement: Placement | None = None
    # The tab the lead is counted under (None = only All / Kiosk form).
    tab: Tab | None = None
    # Short chip text and one sentence for the tooltip (which evidence, and what it means).
    chip: str = ""
    evidence: str = ""
    # Non-Meta channel name (Google Ads, WhatsApp …), when known.
    channel: str | None = None
    campaign: str | None = None
    ad: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def meta_ad(self) -> bool:
        return self.certainty in ("exact", "tagged", "unrecorded")

    @property
    def platform(self) -> Tab | None:
        """The platform that was actually recorded (Facebook / Instagram only); None when it was not."""
        return self.placement if self.placement in ("facebook", "instagram") and self.certainty in ("exact", "tagged") else None  # type: ignore[return-value]


# Meta's {{placement}} values, by their first word: "Facebook_Mobile_Feed", "Instagram_Stories", "Messenger_Home" (older
# docs) or "facebook_feed", "instagram_reels" (newer). Messenger and Audience Network count under Facebook, Threads under
# Instagram, as in the spend split.
PLACEMENT_PREFIXES: tuple[tuple[str, Placement], ...] = (
    ("facebook", "facebook"), ("fb_", "facebook"), ("messenger", "messenger"), ("audience_network", "audience_network"),
    ("an_", "audience_network"), ("instagram", "instagram"), ("ig_", "instagram"), ("threads", "threads"))


def placement_of(value: Any) -> Placement | None:
    """A Meta ``{{placement}}`` value → the app it was shown in (None when empty, unfilled or not recognised). Case-insensitive."""
    raw = re.sub(r"[\s\-+]+", "_", str(value or "").strip().lower())
    if not raw or raw.startswith("{") or raw.startswith("<"):
        return None
    return next((placement for prefix, placement in PLACEMENT_PREFIXES if raw == prefix.rstrip("_") or raw.startswith(prefix)), None)


ORGANIC_PLACEMENTS: dict[str, Tab] = {"facebook_organic": "facebook", "instagram_organic": "instagram"}


def organic_platform(utm_medium: Any, placement: Any) -> Tab | None:
    """``facebook`` / ``instagram`` for a sign-up from NADIA's first-comment link on a post (``placement`` =
    ``facebook_organic`` / ``instagram_organic``, which that link always carries), else None. A ``utm_medium`` of
    ``organic`` alone (no such placement) is not enough to name a platform."""
    raw = str(placement or "").strip().lower()
    if raw in ORGANIC_PLACEMENTS:
        return ORGANIC_PLACEMENTS[raw]
    return None


def is_organic(utm_medium: Any, placement: Any) -> bool:
    """A sign-up that did not come from a paid ad: NADIA's post link, or any link tagged ``utm_medium=organic``."""
    return organic_platform(utm_medium, placement) is not None or str(utm_medium or "").strip().lower() == "organic"


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("+", " ").replace("_", " ").strip().lower())


def _meta(placement: Placement | None, certainty: Certainty, evidence: str, campaign: str | None, ad: str | None) -> Attribution:
    if placement is None:
        return Attribution(certainty="unrecorded", tab="facebook", chip="Meta ad · Facebook or Instagram (not recorded)",
                           evidence=evidence, campaign=campaign, ad=ad)
    tab = TAB_OF[placement]
    label = PLACEMENT_LABEL[placement]
    chip = f"Meta ad · {label}" if placement in ("facebook", "instagram") else f"Meta ad · {label} (counted under {tab.title()})"
    if certainty == "tagged":
        chip += " · tagged"
    return Attribution(certainty=certainty, placement=placement, tab=tab, chip=chip, evidence=evidence, campaign=campaign, ad=ad)


def for_lead_form(platform: str | None) -> Attribution:
    """A Meta lead-form (instant form) lead: ``platform`` is what Meta reported (already mapped to facebook / instagram)."""
    if platform in ("facebook", "instagram"):
        return _meta(platform, "exact", f"Meta reported the form was filled in on {platform.title()}.", None, None)  # type: ignore[arg-type]
    return _meta(None, "unrecorded", "A Meta lead-form lead; Meta did not report whether it was filled in on Facebook or Instagram.",
                 None, None)


def for_instagram_lead(source_label: str) -> Attribution:
    return Attribution(certainty="organic", placement="instagram", tab="instagram", chip="Instagram · organic",
                       evidence=f"{source_label} on NADIA's connected Instagram account (not an ad).")


def _campaign_of(utm_campaign: str, matched_name: str | None) -> str | None:
    if matched_name:
        return matched_name
    raw = (utm_campaign or "").strip()
    if not raw or raw.startswith("<") or raw.startswith("{{"):
        return None  # a placeholder that was never filled in
    return f"Meta campaign {raw}" if NUMERIC.match(raw) else raw


def for_signup(*, utm_source: str | None, utm_medium: str | None, utm_campaign: str | None, attribution_tier: str | None,
               matched_campaign_name: str | None = None, extra: dict[str, Any] | None = None) -> Attribution:
    """A Kiosk Application Form applicant (``ads_website_signups``). ``extra`` may carry ``has_fbclid``, ``utm_content``,
    ``utm_term`` (``{{site_source_name}}`` on our Kiosk links), ``referrer`` and ``placement`` when the form sends them."""
    extra = extra or {}
    source = _norm(utm_source)
    campaign = _campaign_of(utm_campaign or "", matched_campaign_name)
    ad = (str(extra.get("utm_content") or "").strip() or None)
    if ad and (ad.startswith("{{") or ad.startswith("<")):
        ad = None
    first = source.split(" ")[0] if source else ""
    has_fbclid = bool(extra.get("has_fbclid")) or attribution_tier in ("campaign_matched", "fbclid_only")
    referrer = str(extra.get("referrer") or "").lower()

    # 0. NADIA's first-comment link on a Facebook / Instagram post: organic, never a paid ad.
    organic = organic_platform(utm_medium, extra.get("placement"))
    if organic is not None:
        label = PLACEMENT_LABEL[organic]
        return Attribution(certainty="organic", placement=organic, tab=organic, chip=f"{label} · organic post", campaign=campaign, ad=None,
                           evidence=f"Clicked the website link NADIA added as the first comment of a {label} post (not an ad).",
                           extra={"post": ad} if ad else {})
    # 1. Meta's own {{site_source_name}} in utm_term (our Kiosk links: utm_term={{site_source_name}}, utm_source a typed "fb").
    term = _norm(extra.get("utm_term"))
    if term in SITE_SOURCE:
        return _meta(SITE_SOURCE[term], "exact", f"utm_term={term}: filled in by Meta's {{{{site_source_name}}}}, so the "
                     f"click happened on {PLACEMENT_LABEL[SITE_SOURCE[term]]}.", campaign, ad)
    # 1b. Meta's own {{placement}}, when the form sends it.
    shown_in = placement_of(extra.get("placement"))
    if shown_in is not None:
        return _meta(shown_in, "exact", f"placement={str(extra.get('placement')).strip()}: filled in by Meta's {{{{placement}}}}, so the "
                     f"ad was shown on {PLACEMENT_LABEL[shown_in]}.", campaign, ad)
    # 2. Meta's own {{site_source_name}} (also "fb facebook_feed" when {{placement}} was appended).
    if first in SITE_SOURCE:
        code = first
        return _meta(SITE_SOURCE[code], "exact", f"utm_source={code}: filled in by Meta's {{{{site_source_name}}}}, so the "
                     f"click happened on {PLACEMENT_LABEL[SITE_SOURCE[code]]}.", campaign, ad)
    # 3. A typed platform name.
    if source in TAGGED_SOURCE:
        placement = TAGGED_SOURCE[source]
        return _meta(placement, "tagged", f"utm_source={source} was typed into the ad's link. Meta does not change a typed tag, "
                     "so if the ad also ran on other placements they are counted here too.", campaign, ad)
    # 4. A Meta ad without its platform.
    if SAKHI.search(source) or SAKHI.search(utm_campaign or ""):
        return _meta(None, "unrecorded", "A Bank Sakhi lead. Bank Sakhi is the Facebook Page the Facebook and Instagram ads run "
                     "from, and the platform was not recorded, so it is counted under Facebook.", campaign, ad)
    if source in META_WORDS:
        return _meta(None, "unrecorded", f"utm_source={source} says Meta but not which platform.", campaign, ad)
    if has_fbclid:
        return _meta(None, "unrecorded", "The link carried Facebook's click id (fbclid), which Meta adds to clicks on Facebook and "
                     "Instagram alike; the platform was not tagged.", campaign, ad)
    if "instagram.com" in referrer:
        return _meta("instagram", "tagged", "Arrived from instagram.com (referrer).", campaign, ad)
    if "facebook.com" in referrer or "fb.com" in referrer:
        return _meta("facebook", "tagged", "Arrived from facebook.com (referrer).", campaign, ad)

    # 5. Not a Meta ad.
    channel = next((name for word, name in CHANNELS if word in source), None)
    if channel is None and source:
        channel = (utm_source or "").strip()
    if channel is None:
        return Attribution(certainty="none", chip="Direct / untagged link", channel=None, campaign=campaign,
                           evidence="No campaign tag or click id on the link: a direct visit or an untagged link.")
    return Attribution(certainty="none", chip=channel, channel=channel, campaign=campaign,
                       evidence=f"utm_source={(utm_source or '').strip()}: not a Meta ad.")


BREAKDOWN_KEYS = ("facebook_exact", "facebook_tagged", "facebook_unrecorded", "facebook_organic", "instagram_exact", "instagram_tagged",
                  "instagram_organic", "kiosk_meta", "kiosk_other")


def breakdown(items: list[tuple[str, Attribution]]) -> dict[str, int]:
    """(kind, attribution) pairs → counts that reconcile: facebook = facebook_*, instagram = instagram_*,
    kiosk = kiosk_meta + kiosk_other, all = facebook + instagram + kiosk_other."""
    out = dict.fromkeys(BREAKDOWN_KEYS, 0)
    for kind, a in items:
        if a.tab is not None:
            out[f"{a.tab}_{a.certainty}"] += 1
        if kind == "kiosk":
            # kiosk_meta = Kiosk applicants that came from Facebook or Instagram (a Meta ad, or a NADIA post's link).
            out["kiosk_meta" if a.meta_ad or a.tab is not None else "kiosk_other"] += 1
    return out
