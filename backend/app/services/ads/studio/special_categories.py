"""Special ad categories (Unit 5, X-13) and the pending Eko decision D-12. Pure validation: no I/O.

Meta requires every campaign to declare ``special_ad_categories`` (``NONE`` when none applies) and, when a category is
declared, a ``special_ad_category_country``. For housing, employment and financial products and services Meta enforces
audience restrictions with a hard error. Source: Marketing API "Special Ad Categories" and campaign reference, read
15 Dec 2026 (contract item, to be verified live — Kind M):

* age fixed to 18–65+; no gender narrowing;
* no postal-code (``zips``) or other sub-city location types, no location exclusion;
* location radius at least 15 miles (US/Canada) or 15 km (Europe). India is not named; NADIA applies the stricter
  15-mile (24.2 km) minimum;
* no lookalike audiences and restricted detailed targeting (NADIA builds neither).
* whole states / regions (``geo_locations.regions``) are allowed: they are not a sub-city location type and have no
  radius. NADIA's State targeting relies on this (same Meta page; not verified against live Meta).

**NADIA does not decide which category Eko's campaigns belong to.** Whether the SBI CSP / ESAF Banking Touch Point
recruitment ads are financial products and services, employment, or neither is Eko's compliance decision (D-12,
pending). Until it is recorded, every Ad Studio draft needs an explicit declaration by an Owner or Admin (recorded in
the audit trail) before it can be published or started, and the validator always enforces the declared category's
restrictions. Meta also documents a separate ad-set field, ``regional_regulated_categories`` (``INDIA_FINSERV`` for
ad sets targeting India), which is an input to D-12; NADIA does not send it until that decision is made.
"""

from __future__ import annotations

CATEGORIES = ("NONE", "FINANCIAL_PRODUCTS_SERVICES", "EMPLOYMENT", "HOUSING", "ISSUES_ELECTIONS_POLITICS")
RESTRICTED = ("FINANCIAL_PRODUCTS_SERVICES", "EMPLOYMENT", "HOUSING")
NOT_SUPPORTED = ("ISSUES_ELECTIONS_POLITICS",)  # needs Meta's separate authorization + disclaimer flow, not built in NADIA
MIN_RADIUS_KM = 24.2  # 15 miles: the stricter documented minimum (India not named by Meta)
COUNTRY = "IN"
D12_NOTE = ("Eko has not yet decided whether its SBI CSP / ESAF recruitment campaigns fall under a special ad category (decision D-12). "
            "An Owner or Admin must declare the category for each ad, following Eko's compliance guidance, before it is published.")
DOCS = "https://developers.facebook.com/docs/marketing-api/audiences/special-ad-category/"


def declaration_of(brief: dict | None) -> dict | None:
    decl = (brief or {}).get("special_ad_category")
    return decl if isinstance(decl, dict) and decl.get("status") == "declared" and decl.get("categories") else None


def normalize(categories: list[str]) -> list[str]:
    wanted = [c.strip().upper() for c in categories if isinstance(c, str) and c.strip()]
    wanted = list(dict.fromkeys(wanted))
    unknown = [c for c in wanted if c not in CATEGORIES]
    if unknown:
        raise ValueError("Unknown special ad category: " + ", ".join(unknown) + ".")
    if not wanted:
        raise ValueError("Declare at least one value (NONE when no special ad category applies).")
    if "NONE" in wanted and len(wanted) > 1:
        raise ValueError("NONE cannot be combined with another category.")
    if any(c in NOT_SUPPORTED for c in wanted):
        raise ValueError("Ads about social issues, elections or politics need Meta's separate authorization; NADIA cannot publish them.")
    return wanted


def restricted(categories: list[str]) -> bool:
    return any(c in RESTRICTED for c in categories)


def violations(categories: list[str], meta_targeting: dict) -> list[dict]:
    """The declared categories' restrictions broken by this targeting (empty list = allowed). Always enforced."""
    if not restricted(categories):
        return []
    out: list[dict] = []
    age_min, age_max = meta_targeting.get("age_min"), meta_targeting.get("age_max")
    if (age_min not in (None, 18)) or (age_max not in (None, 65)):
        out.append({"rule": "age", "message": "A special ad category ad must reach ages 18 to 65+ (no age narrowing)."})
    if meta_targeting.get("genders"):
        out.append({"rule": "gender", "message": "A special ad category ad cannot target one gender."})
    geo = meta_targeting.get("geo_locations") or {}
    if geo.get("zips"):
        out.append({"rule": "postal_code", "message": "A special ad category ad cannot target PIN codes; choose districts instead."})
    # ``regions`` (whole states), ``countries`` and ``cities`` stay allowed; only the types below are refused.
    for kind in ("subcities", "neighborhoods", "metro_areas", "small_geo_areas", "electoral_districts"):
        if geo.get(kind):
            out.append({"rule": "location_type", "message": f"A special ad category ad cannot use {kind.replace('_', ' ')}."})
    if meta_targeting.get("excluded_geo_locations"):
        out.append({"rule": "location_exclusion", "message": "A special ad category ad cannot exclude locations."})
    for loc in (geo.get("custom_locations") or []) + (geo.get("cities") or []):
        radius = loc.get("radius")
        unit = (loc.get("distance_unit") or "kilometer").lower()
        km = float(radius) * (1.609344 if unit.startswith("mile") else 1.0) if radius is not None else None
        if km is not None and km < MIN_RADIUS_KM - 1e-6:
            out.append({"rule": "radius", "message": f"A special ad category ad needs a location radius of at least 15 miles "
                                                     f"({MIN_RADIUS_KM:g} km); this one is {km:g} km."})
            break
    for key in ("flexible_spec", "exclusions", "custom_audiences", "excluded_custom_audiences", "interests", "behaviors"):
        if meta_targeting.get(key):
            out.append({"rule": "detailed_targeting", "message": "A special ad category ad cannot use these audience options in NADIA."})
            break
    return out


def widen_radii(categories: list[str] | None, meta_targeting: dict) -> tuple[dict, int]:
    """A restricted category needs every location circle at least ``MIN_RADIUS_KM`` wide. District anchors are drawn at
    12–25 km, so they are widened to the minimum here (same centres) instead of the publish being refused. Returns the
    targeting (a copy when changed) and how many circles were widened."""
    if not restricted(categories or []):
        return meta_targeting, 0
    geo = meta_targeting.get("geo_locations") or {}
    widened = 0
    new_geo = dict(geo)
    for kind in ("custom_locations", "cities"):
        locs = []
        for loc in geo.get(kind) or []:
            radius = loc.get("radius")
            unit = (loc.get("distance_unit") or "kilometer").lower()
            km = float(radius) * (1.609344 if unit.startswith("mile") else 1.0) if radius is not None else None
            if km is not None and km < MIN_RADIUS_KM - 1e-6:
                loc = {**loc, "radius": MIN_RADIUS_KM, "distance_unit": "kilometer"}
                widened += 1
            locs.append(loc)
        if kind in geo:
            new_geo[kind] = locs
    if not widened:
        return meta_targeting, 0
    return {**meta_targeting, "geo_locations": new_geo}, widened


def campaign_fields(categories: list[str] | None) -> dict:
    """What the campaign body carries. Undeclared → ``[]`` with publishing blocked elsewhere (never sent undeclared)."""
    if not categories:
        return {"special_ad_categories": []}
    body: dict = {"special_ad_categories": list(categories)}
    if any(c != "NONE" for c in categories):
        body["special_ad_category_country"] = [COUNTRY]
    return body


def rules_out() -> dict:
    """The restrictions the interface needs to adapt its controls (the server still validates everything)."""
    return {"restricted": list(RESTRICTED), "notSupported": list(NOT_SUPPORTED), "ageMin": 18, "ageMax": 65, "gender": "all",
            "postalCodes": False, "minRadiusKm": MIN_RADIUS_KM, "docs": DOCS, "verifiedLive": False}
