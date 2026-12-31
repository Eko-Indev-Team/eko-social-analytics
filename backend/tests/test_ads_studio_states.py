"""Ad Studio state targeting: whole states as Meta ``geo_locations.regions`` (keys looked up with a *mocked* Meta targeting
search), fail-closed when a state cannot be resolved, districts narrowing their own state, and the special-category check.
Synthetic places and keys only; never real Meta."""

from __future__ import annotations

import httpx
import pytest

from app.schemas.ads_studio import TargetingIn
from app.services.ads.studio import payload, publish, rules, special_categories
from app.services.ads.studio import targeting as tg
from app.services.ads.studio.meta import MetaConfig, MetaStudioClient

from .test_ads_studio_rules import DATASETS, PNG, TARGETING, TOKEN, FakeMeta

# Synthetic region keys (not Meta's real ones).
REGION_KEYS = {"Gujarat": "9001", "Punjab": "9002", "Haryana": "9003", "Odisha": "9004"}


class RegionMeta(FakeMeta):
    """FakeMeta that also answers region searches. ``missing`` states get no match; Punjab also returns a same-named
    region outside India and a fuzzy Indian hit first, which must never be chosen."""

    def __init__(self, missing: tuple[str, ...] = (), **kw):
        super().__init__(**kw)
        self.missing = set(missing)
        self.region_searches: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if request.url.path.endswith("/search") and params.get("location_types") == '["region"]':
            self.requests.append((request.method, "search", None, request))
            self.region_searches.append(dict(params))
            q = params.get("q")
            rows = [{"key": "5555", "name": f"{q} Extra", "type": "region", "country_code": "IN"},
                    {"key": "7777", "name": q, "type": "region", "country_code": "PK"}]
            if q in REGION_KEYS and q not in self.missing:
                rows.append({"key": REGION_KEYS[q], "name": "Orissa" if q == "Odisha" else q, "type": "region", "country_code": "IN"})
            return httpx.Response(200, json={"data": rows})
        return super().handle(request)


def _client(meta: FakeMeta) -> MetaStudioClient:
    return MetaStudioClient(MetaConfig(token=TOKEN, api_version="v26.0", account_id="act_42", page_id="page_1"), transport=meta.transport)


def _payload(targeting: dict) -> dict:
    return payload.build(brief=dict(rules.DEFAULT_BRIEF), copy=rules.caption_to_copy(2), targeting=targeting,
                         destination={"url": "https://kiosk.eko.in/signup", "number": None}, page_id="123", pixel_id=None, has_image=True)


# ------------------------------------------------------------------------------------------------- states list
def test_state_names_are_normalised_and_unknown_ones_refused():
    assert len(tg.INDIAN_STATES) == 36 and len(set(tg.INDIAN_STATES)) == 36
    assert tg.normalize_states(["gujarat", " Orissa ", "Jammu & Kashmir", "Gujarat", ""]) == ["Gujarat", "Odisha", "Jammu and Kashmir"]
    with pytest.raises(ValueError, match="Atlantis"):
        tg.normalize_states(["Gujarat", "Atlantis"])
    with pytest.raises(ValueError):  # the API refuses it (422), never drops it
        TargetingIn(states=["Testpur"])
    assert TargetingIn(states=["punjab"]).states == ["Punjab"]


def test_district_options_carry_the_official_state_name():
    by_name = {d["name"]: d for d in tg.districts_available(DATASETS)}
    assert by_name["Samplegarh"]["state"] == "Haryana" and by_name["Villagedist"]["state"] == "Punjab"


# ------------------------------------------------------------------------------------------------- combination rule
def test_states_without_districts_are_sent_whole_and_never_all_india():
    out = tg.resolve(DATASETS, districts=[], village_codes=[], states=["Gujarat", "Punjab"], **TARGETING)
    assert out["states"] == ["Gujarat", "Punjab"] and out["region_states"] == ["Gujarat", "Punjab"] and out["narrowed_states"] == {}
    assert "countries" not in out["meta_targeting"]["geo_locations"]  # regions are added at publish, never all of India
    assert any("Whole state: Gujarat, Punjab" in n for n in out["notes"])


def test_a_picked_district_narrows_its_own_state_only():
    out = tg.resolve(DATASETS, districts=["Samplegarh"], village_codes=[], states=["Haryana", "Gujarat"], **TARGETING)
    assert out["narrowed_states"] == {"Haryana": ["Samplegarh"]} and out["region_states"] == ["Gujarat"]
    assert len(out["meta_targeting"]["geo_locations"]["custom_locations"]) == 1
    # A village PIN narrows its state the same way.
    v = tg.resolve(DATASETS, districts=[], village_codes=["V-001"], states=["Punjab"], **TARGETING)
    assert v["narrowed_states"] == {"Punjab": ["Villagedist"]} and v["region_states"] == [] and v["pincodes"] == ["140001"]


def test_districts_and_villages_outside_the_chosen_states_are_removed_with_a_note():
    out = tg.resolve(DATASETS, districts=["Samplegarh", "Villagedist"], village_codes=["V-001"], states=["Gujarat"], **TARGETING)
    assert out["districts"] == [] and out["anchors"] == [] and out["pincodes"] == [] and out["region_states"] == ["Gujarat"]
    assert "custom_locations" not in out["meta_targeting"]["geo_locations"] and "zips" not in out["meta_targeting"]["geo_locations"]
    assert any("outside the chosen states" in n and "Samplegarh" in n for n in out["notes"])


def test_an_unresolved_district_in_a_chosen_state_narrows_it():
    out = tg.resolve(DATASETS, districts=["Jaipur"], village_codes=[], states=["Rajasthan", "Punjab"], **TARGETING)
    assert out["unresolved_districts"] == ["Jaipur"] and out["narrowed_states"] == {"Rajasthan": ["Jaipur"]}
    assert out["region_states"] == ["Punjab"]


def test_no_states_keeps_the_old_behaviour():
    out = tg.resolve(DATASETS, districts=[], village_codes=[], **TARGETING)
    assert out["meta_targeting"]["geo_locations"] == {"countries": ["IN"]} and out["states"] == [] and out["region_states"] == []


def test_payload_review_shows_the_states():
    t = tg.resolve(DATASETS, districts=["Samplegarh"], village_codes=[], states=["Haryana", "Gujarat"], **TARGETING)
    review = _payload(t)["review"]["states"]
    assert review["chosen"] == ["Haryana", "Gujarat"] and review["whole_states"] == ["Gujarat"]
    assert review["narrowed_to_districts"] == {"Haryana": ["Samplegarh"]} and "looked up on Meta" in review["note"]


# ------------------------------------------------------------------------------------------------- publish (mocked Meta)
def test_publish_resolves_states_to_meta_regions(provider_write_scope):
    meta = RegionMeta()
    t = tg.resolve(DATASETS, districts=["Samplegarh"], village_codes=[], states=["Haryana", "Gujarat", "Punjab", "Odisha"], **TARGETING)
    with _client(meta) as client:
        out = publish.publish(client, _payload(t), image=PNG, image_content_type="image/png", unresolved=[], states=t["region_states"])
    assert out.error is None, out.error
    assert [s["q"] for s in meta.region_searches] == ["Gujarat", "Punjab", "Odisha"]
    assert all(s["type"] == "adgeolocation" and s["country_code"] == "IN" for s in meta.region_searches)
    adset = next(r[2] for r in meta.requests if r[1] == "act_42/adsets")
    geo = adset["targeting"]["geo_locations"]
    # Exact Indian name matches only ("Orissa" is Odisha's alias); the PK region and the fuzzy hit are never used.
    assert geo["regions"] == [{"key": "9001"}, {"key": "9002"}, {"key": "9004"}]
    assert len(geo["custom_locations"]) == 1 and "countries" not in geo  # Haryana narrowed to its district


def test_an_unresolvable_state_blocks_the_publish_before_anything_is_created(provider_write_scope):
    meta = RegionMeta(missing=("Punjab",))
    t = tg.resolve(DATASETS, districts=[], village_codes=[], states=["Gujarat", "Punjab"], **TARGETING)
    with _client(meta) as client:
        out = publish.publish(client, _payload(t), image=PNG, image_content_type="image/png", unresolved=[], states=t["region_states"])
    assert out.meta_ids == {} and "Punjab" in out.error and "Nothing was published" in out.error
    assert not [r for r in meta.requests if r[0] == "POST"]


# ------------------------------------------------------------------------------------------------- special categories
def test_special_categories_allow_regions_and_keep_every_other_restriction():
    cats = ["FINANCIAL_PRODUCTS_SERVICES"]
    ok = {"geo_locations": {"regions": [{"key": "9001"}]}, "age_min": 18, "age_max": 65}
    assert special_categories.violations(cats, ok) == []
    t = tg.resolve(DATASETS, districts=[], village_codes=[], states=["Gujarat"], **{**TARGETING, "age_min": 18, "age_max": 65})
    assert special_categories.violations(cats, t["meta_targeting"]) == []
    bad = {"geo_locations": {"regions": [{"key": "9001"}], "zips": [{"key": "IN:140001"}]}, "age_min": 21, "age_max": 65, "genders": [2]}
    assert {v["rule"] for v in special_categories.violations(cats, bad)} == {"age", "gender", "postal_code"}
