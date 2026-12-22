"""Objective / optimisation / destination compatibility (Unit 5, P0-9). Pure: no I/O. The backend is authoritative; the
Ad Studio wizard reads the same matrix from ``GET /ads/studio/options`` (``compatibility``).

Source: Meta Marketing API reference for the campaign (``#odax-mapping``) and ad set objects, read 15 Dec 2026 for the
pinned version (``META_ADS_API_VERSION``, v26.0). Mocked tests prove only that NADIA sends what this table says; the
table itself is a **contract item still to be verified against the live API** (Kind M).

Three outcomes:

* ``supported`` — NADIA builds and may send this combination (still paused until activated).
* ``unsupported`` — not a documented combination (e.g. Leads + Link clicks to a website, Traffic + Offsite
  conversions); refused before any Meta call (422 ``unsupported_combination``).
* ``not_implemented`` — documented by Meta but not built in NADIA (Engagement, Sales, Leads to a website without a
  pixel); refused with that reason. NADIA does not claim Ads Manager parity.
"""

from __future__ import annotations

from dataclasses import dataclass, field

SUPPORTED, UNSUPPORTED, NOT_IMPLEMENTED = "supported", "unsupported", "not_implemented"
DOCS = "https://developers.facebook.com/docs/marketing-api/reference/ad-campaign-group/#odax-mapping"
OBJECTIVES = ("leads", "traffic", "awareness", "engagement", "sales")
DESTINATIONS = ("website", "lead_form")


@dataclass(frozen=True)
class Combination:
    objective: str
    destination: str
    status: str
    reason: str | None = None
    meta_objective: str | None = None
    optimization_goal: str | None = None
    billing_event: str = "IMPRESSIONS"
    destination_type: str | None = None
    promoted_object: str | None = None     # "page" | "pixel_lead" | None
    requires: tuple[str, ...] = field(default=())  # "page", "pixel", "lead_form_permissions"

    def as_dict(self) -> dict:
        return {"objective": self.objective, "destination": self.destination, "status": self.status, "reason": self.reason,
                "metaObjective": self.meta_objective, "optimizationGoal": self.optimization_goal, "billingEvent": self.billing_event,
                "destinationType": self.destination_type, "promotedObject": self.promoted_object, "requires": list(self.requires)}


def evaluate(objective: str, destination: str, *, pixel_configured: bool) -> Combination:
    objective = (objective or "leads").lower()
    destination = destination if destination in DESTINATIONS else "website"
    if destination == "lead_form":
        if objective != "leads":
            return Combination(objective, destination, UNSUPPORTED,
                               "Meta lead forms (Instant Forms) need the Leads objective.")
        return Combination(objective, destination, SUPPORTED, None, "OUTCOME_LEADS", "LEAD_GENERATION", "IMPRESSIONS", "ON_AD", "page",
                           ("page", "lead_form_permissions"))
    if objective == "leads":
        if not pixel_configured:
            return Combination(objective, destination, NOT_IMPLEMENTED,
                               "Leads sent to a website need a Meta pixel (META_ADS_PIXEL_ID) so Meta can optimise for the Lead event. "
                               "Optimising Leads for link clicks is not a documented combination. Use a Meta lead form, or the "
                               "Traffic objective.", requires=("pixel",))
        return Combination(objective, destination, SUPPORTED, None, "OUTCOME_LEADS", "OFFSITE_CONVERSIONS", "IMPRESSIONS", None,
                           "pixel_lead", ("pixel",))
    if objective == "traffic":
        return Combination(objective, destination, SUPPORTED, None, "OUTCOME_TRAFFIC", "LINK_CLICKS", "IMPRESSIONS")
    if objective == "awareness":
        return Combination(objective, destination, SUPPORTED, None, "OUTCOME_AWARENESS", "REACH", "IMPRESSIONS", None, "page", ("page",))
    if objective in ("engagement", "sales"):
        return Combination(objective, destination, NOT_IMPLEMENTED,
                           f"The {objective.capitalize()} objective is not available in NADIA yet (it needs settings NADIA does not "
                           "build: post / video / page engagement, or a sales pixel and catalogue).")
    return Combination(objective, destination, UNSUPPORTED, "Unknown objective.")


def matrix(*, pixel_configured: bool) -> list[dict]:
    return [evaluate(o, d, pixel_configured=pixel_configured).as_dict() for o in OBJECTIVES for d in DESTINATIONS]


PLACEMENTS = {"facebook": ("facebook",), "instagram": ("instagram",), "both": ("facebook", "instagram")}


def placement_problem(platform: str, *, has_instagram_identity: bool) -> str | None:
    """Placement compatibility NADIA can check locally (Meta decides the rest when the paused creative is created)."""
    if platform not in PLACEMENTS:
        return "Choose Facebook, Instagram or both."
    if platform == "instagram" and not has_instagram_identity:
        return "Instagram placements need the Instagram account the ad runs as."
    return None
