"""Several ads, one budget: a draft with 2–4 ads in one ad set, and adding 1–4 ads to an existing ad set under its own
budget. Meta is always simulated (``httpx.MockTransport``); every id and value is synthetic. Nothing reaches real Meta."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import AdsEntity, AdsOperation, AdsStudioAdImage, AdsStudioDraft, Workspace
from app.services.ads import write_policy
from app.services.ads.studio import existing, multi, payload, publish, rules, targeting as tg
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api
from .test_ads_studio_api import LIVE, declare, make_draft, reference, set_limit, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import DATASETS, JPEG, PNG, TARGETING, FakeMeta, _client

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

AD_SET, CAMPAIGN, ACCOUNT = "777", "555", "42"


def copy_in(index: int) -> dict:
    c = rules.caption_to_copy(index)
    return {"headlineLine1": c["headline_line1"], "headlineLine2": c["headline_line2"], "subheading": c["subheading"],
            "primaryText": c["primary_text"], "description": c["description"], "bullets": c["bullets"], "ctaText": c["cta_text"],
            "source": "locked_caption", "captionIndex": index}


def extra(index: int, position: int) -> dict:
    c = rules.caption_to_copy(index)
    c["cta"] = rules.CTA_TO_META_TYPE[c["cta_text"]]
    return {**c, "position": position}


class AdSetMeta(FakeMeta):
    """FakeMeta plus one existing ad set (777) in campaign 555 with its ads, and numbered ids for new creatives / ads."""

    def __init__(self, ad_set: dict | None = None, campaign: dict | None = None, ads: list | None = None, **kw):
        super().__init__(**kw)
        self.ad_set = {"id": AD_SET, "name": "ESAF - Agent Leads", "campaign_id": CAMPAIGN, "status": "ACTIVE", "effective_status": "ACTIVE",
                       "daily_budget": "100000", "optimization_goal": "OFFSITE_CONVERSIONS", "billing_event": "IMPRESSIONS",
                       "destination_type": "WEBSITE", "promoted_object": {"pixel_id": "pixel_1", "custom_event_type": "LEAD"},
                       "targeting": {"age_min": 21, "age_max": 55, "geo_locations": {"countries": ["IN"]},
                                     "publisher_platforms": ["facebook", "instagram"]}, **(ad_set or {})}
        self.campaign = {"id": CAMPAIGN, "name": "ESAF - Agent Leads", "objective": "OUTCOME_LEADS", "status": "ACTIVE",
                         "effective_status": "ACTIVE", "special_ad_categories": [], **(campaign or {})}
        self.ads = ads if ads is not None else [{"id": "901", "effective_status": "ACTIVE"}]
        self.n = {"adcreatives": 0, "ads": 0}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split("/", 2)[2]
        body = json.loads(request.content) if request.headers.get("content-type", "").startswith("application/json") else None
        if request.method == "GET" and path in (AD_SET, CAMPAIGN, f"{AD_SET}/ads"):
            self.requests.append(("GET", path, body, request))
            return httpx.Response(200, json=self.ad_set if path == AD_SET else self.campaign if path == CAMPAIGN else {"data": self.ads})
        if request.method == "POST" and path in ("act_42/adcreatives", "act_42/ads"):
            self.requests.append(("POST", path, body, request))
            edge = path.rsplit("/", 1)[-1]
            self.n[edge] += 1
            return httpx.Response(200, json={"id": f"new_{edge}_{self.n[edge]}"})
        return super().handle(request)


def posts(meta) -> list:
    return [(p, b) for m, p, b, _r in meta.requests if m == "POST"]


def _build(extra_ads=None, extra_images=frozenset()) -> dict:
    t = tg.resolve(DATASETS, districts=["Testpur"], village_codes=[], **TARGETING)
    return payload.build(brief={**rules.DEFAULT_BRIEF}, copy={**rules.caption_to_copy(2), "cta": "LEARN_MORE"}, targeting=t,
                         destination={"url": "https://kiosk.eko.in/signup", "number": None}, page_id="page_1", pixel_id="pixel_1",
                         has_image=True, extra_ads=extra_ads, extra_images=extra_images)


@pytest.fixture
def synced(connection):
    """The synced hierarchy (as the Meta sync stores it): campaign 555 → ad set 777 → ads 901 (active), 902 (paused)."""
    now = utcnow()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        base = dict(workspace_id=DEV_WORKSPACE, account_id=ACCOUNT, last_seen_at=now)
        s.add_all([
            AdsEntity(level="campaign", meta_id=CAMPAIGN, name="ESAF - Agent Leads", status="ACTIVE", effective_status="ACTIVE",
                      objective="OUTCOME_LEADS", details={}, **base),
            AdsEntity(level="adset", meta_id=AD_SET, campaign_id=CAMPAIGN, name="ESAF - Agent Leads", status="ACTIVE",
                      effective_status="ACTIVE", details={"daily_budget": "100000", "optimization_goal": "OFFSITE_CONVERSIONS"}, **base),
            AdsEntity(level="ad", meta_id="901", campaign_id=CAMPAIGN, adset_id=AD_SET, status="ACTIVE", effective_status="ACTIVE", details={}, **base),
            AdsEntity(level="ad", meta_id="902", campaign_id=CAMPAIGN, adset_id=AD_SET, status="PAUSED", effective_status="PAUSED", details={}, **base),
        ])
        s.commit()


def set_control(connection, value: str) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(Workspace).where(Workspace.id == DEV_WORKSPACE).values(external_ads_control=value))
        s.commit()


def existing_draft(client, ads=(1,), **over) -> dict:
    body = {"campaignId": CAMPAIGN, "adSetId": AD_SET, "ads": [copy_in(i) for i in ads], "url": "kiosk.eko.in/apply-now", **over}
    r = client.post(api("/ads/studio/drafts/existing"), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def ready_existing(client, ads=(1,)) -> dict:
    d = existing_draft(client, ads)
    assert client.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"}).status_code == 200
    declare(client, d["id"])
    return client.get(api(f"/ads/studio/drafts/{d['id']}")).json()


# ------------------------------------------------------------------------------------------------ payload (unit)
def test_the_single_ad_payload_is_unchanged():
    single = _build()
    assert "ads" not in single and "ads_in_ad_set" not in single["review"]
    assert _build(extra_ads=[]) == single and _build(extra_ads=None) == single


def test_extra_ads_share_the_ad_set_link_and_url_parameters_but_not_the_copy():
    body = _build(extra_ads=[extra(3, 2), extra(4, 3)], extra_images={3})
    assert [a["position"] for a in body["ads"]] == [2, 3] and body["review"]["ads_in_ad_set"] == 3
    first = body["ad_creative"]["object_story_spec"]["link_data"]
    for item, index in zip(body["ads"], (3, 4)):
        link = item["ad_creative"]["object_story_spec"]["link_data"]
        assert link["link"] == first["link"] and link["message"] == rules.caption_to_copy(index)["primary_text"]
        assert item["ad"]["adset_id"] == body["ad"]["adset_id"] == payload.PLACEHOLDER_ADSET_ID
        assert item["ad"]["url_tags"] == body["ad"]["url_tags"] and item["ad"]["status"] == "PAUSED"
    assert body["ads"][0]["image"] == "ad 1" and body["ads"][1]["image"] == "own"
    assert "campaign" in body and "ad_set" in body  # still one campaign and one ad set (one budget)


def test_publishing_several_ads_puts_them_all_in_one_ad_set_paused(provider_write_scope):
    meta = AdSetMeta()
    with _client(meta) as client:
        out = publish.publish(client, _build(extra_ads=[extra(3, 2), extra(4, 3)], extra_images={3}), image=PNG,
                              image_content_type="image/png", unresolved=[], extra_images={3: (JPEG, "image/jpeg")})
    assert out.error is None
    paths = [p for p, _b in posts(meta)]
    assert paths.count("act_42/campaigns") == 1 and paths.count("act_42/adsets") == 1
    assert paths.count("act_42/adcreatives") == 3 and paths.count("act_42/ads") == 3 and paths.count("act_42/adimages") == 2
    ads = [b for p, b in posts(meta) if p == "act_42/ads"]
    assert {a["adset_id"] for a in ads} == {"id_adsets"} and {a["status"] for a in ads} == {"PAUSED"}
    assert [a["creative"]["creative_id"] for a in ads] == ["new_adcreatives_1", "new_adcreatives_2", "new_adcreatives_3"]
    assert out.meta_ids["ad_id"] == "new_ads_1" and out.meta_ids["ad_id_2"] == "new_ads_2" and out.meta_ids["ad_id_3"] == "new_ads_3"
    assert out.meta_ids["image_hash_3"] == "hash123" and "image_hash_2" not in out.meta_ids
    creatives = [b for p, b in posts(meta) if p == "act_42/adcreatives"]
    assert all(c["object_story_spec"]["page_id"] == "page_1" and c["object_story_spec"]["link_data"]["image_hash"] == "hash123" for c in creatives)


def test_publishing_to_an_existing_ad_set_creates_only_creatives_and_ads(provider_write_scope):
    target = existing.target_from(AdSetMeta().ad_set, AdSetMeta().campaign, 1, account_id=ACCOUNT)
    body = payload.build_existing(brief=dict(rules.DEFAULT_BRIEF), copy={**rules.caption_to_copy(1), "cta": "LEARN_MORE"},
                                  destination={"url": "https://kiosk.eko.in/apply-now", "number": None}, page_id="page_1", has_image=True,
                                  target=target, extra_ads=[extra(2, 2)])
    assert "campaign" not in body and "ad_set" not in body and body["review"]["budget_changed"] is False
    meta = AdSetMeta()
    with _client(meta) as client:
        out = publish.publish_existing(client, body, image=PNG, image_content_type="image/png", ref="r1")
    assert out.error is None
    paths = [p for p, _b in posts(meta)]
    assert paths == ["act_42/adimages", "act_42/adcreatives", "act_42/ads", "act_42/adcreatives", "act_42/ads"]
    assert {b["adset_id"] for p, b in posts(meta) if p == "act_42/ads"} == {AD_SET}
    assert {b["status"] for p, b in posts(meta) if p == "act_42/ads"} == {"PAUSED"}


def test_the_write_policy_allows_create_ad_only_with_full_control():
    assert "create_ad" in write_policy.ACTIONS and "create_ad" in write_policy.FULL and "create_ad" not in write_policy.PAUSE_ONLY


def test_budget_of_the_ad_set_campaign_and_lifetime():
    assert existing.budget_of({"daily_budget": "100000"}, {})["daily_amount"] == 1000
    cbo = existing.budget_of({}, {"daily_budget": "250000"})
    assert (cbo["level"], cbo["kind"], cbo["daily_amount"]) == ("campaign", "daily", 2500)
    from datetime import datetime, timedelta, timezone

    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    life = existing.budget_of({"lifetime_budget": "1000000", "budget_remaining": "300000", "end_time": (now + timedelta(days=3)).isoformat()},
                              {}, now=now)
    assert (life["kind"], life["amount"], life["daily_amount"]) == ("lifetime", 10000, 1000)
    assert existing.budget_of({}, {})["daily_amount"] is None


def test_a_lead_form_ad_set_does_not_fit():
    ok, reason = existing.fit({"destination_type": "ON_AD", "optimization_goal": "LEAD_GENERATION"}, {})
    assert not ok and "Instant Form" in reason
    assert existing.fit({"destination_type": "WEBSITE", "optimization_goal": "OFFSITE_CONVERSIONS", "promoted_object": {}}, {})[0] is False
    assert existing.fit({"effective_status": "DELETED"}, {})[0] is False


def test_more_than_four_ads_is_flagged():
    assert existing.counts(3, 2)["over_recommended"] and existing.counts(3, 2)["ads_after"] == 5
    assert not existing.counts(2, 2)["over_recommended"]


# ------------------------------------------------------------------------------------------------ several ads in a new campaign
def test_a_multi_ad_draft_publishes_activates_pauses_and_resumes_every_ad(studio, reference, live_dev_workspace, connection):
    meta = AdSetMeta()
    client = studio(meta=meta, **LIVE)
    d = make_draft(client, extraAds=[copy_in(1), copy_in(2)])
    assert d["adCount"] == 3 and [a["position"] for a in d["extraAds"]] == [2, 3] and not posts(meta)
    assert [a["position"] for a in d["payload"]["ads"]] == [2, 3]
    url = api(f"/ads/studio/drafts/{d['id']}")
    assert client.put(f"{url}/ads/2/image", content=JPEG, headers={"content-type": "image/jpeg"}).status_code == 200
    assert client.get(f"{url}/ads/2/image").content == JPEG
    assert client.put(f"{url}/ads/5/image", content=JPEG, headers={"content-type": "image/jpeg"}).status_code == 422
    assert client.put(f"{url}/ads/4/image", content=JPEG, headers={"content-type": "image/jpeg"}).status_code == 404  # no ad 4
    r = client.put(f"{url}/ads", json={"ads": [copy_in(4), copy_in(5), copy_in(1), copy_in(2)]})
    assert r.status_code == 422  # at most 3 extra ads (4 in all)
    assert client.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"}).status_code == 200
    declare(client, d["id"])
    r = client.post(f"{url}/publish")
    assert r.status_code == 200 and r.json()["status"] == "built", r.text
    out = r.json()
    assert [a["adId"] for a in out["extraAds"]] == ["new_ads_2", "new_ads_3"] and out["metaIds"]["adId"] == "new_ads_1"
    assert {b["adset_id"] for p, b in posts(meta) if p == "act_42/ads"} == {"id_adsets"}
    assert [p for p, _b in posts(meta)].count("act_42/adsets") == 1
    set_limit(client, 1000)
    before = len(posts(meta))
    r = client.post(f"{url}/activate", json={"confirmDailyBudget": 400})
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    flipped = [(p, b["status"]) for p, b in posts(meta)[before:]]
    assert flipped == [("id_campaigns", "ACTIVE"), ("id_adsets", "ACTIVE"), ("new_ads_1", "ACTIVE"), ("new_ads_2", "ACTIVE"),
                       ("new_ads_3", "ACTIVE")]
    assert {"ad", "ad_2", "ad_3"} <= set(r.json()["providerState"]["objects"])
    before = len(posts(meta))
    r = client.post(f"{url}/delivery", json={"status": "paused"})
    assert r.status_code == 200 and r.json()["status"] == "built", r.text
    assert [(p, b["status"]) for p, b in posts(meta)[before:]] == [("id_campaigns", "PAUSED")]  # the campaign stops every ad
    before = len(posts(meta))
    r = client.post(f"{url}/delivery", json={"status": "active", "confirmDailyBudget": 400})
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    assert [p for p, _b in posts(meta)[before:]] == ["id_campaigns", "id_adsets", "new_ads_1", "new_ads_2", "new_ads_3"]
    assert client.get(api("/ads/studio/drafts"), params={"metaAdId": "new_ads_3"}).json()[0]["id"] == d["id"]


def test_removing_an_extra_ad_removes_its_picture(studio, reference, live_dev_workspace, connection):
    client = studio(**LIVE)
    d = make_draft(client, extraAds=[copy_in(1), copy_in(2)])
    url = api(f"/ads/studio/drafts/{d['id']}")
    assert client.put(f"{url}/ads/3/image", content=JPEG, headers={"content-type": "image/jpeg"}).status_code == 200
    r = client.put(f"{url}/ads", json={"ads": [copy_in(4)]})
    assert r.status_code == 200 and r.json()["adCount"] == 2 and r.json()["extraAds"][0]["hasImage"] is False
    with Session(bind=connection) as s:
        assert s.scalars(select(AdsStudioAdImage).where(AdsStudioAdImage.draft_id == d["id"])).all() == []
    assert client.delete(f"{url}/ads/2/image").status_code == 200


def test_a_single_ad_draft_is_unchanged(studio, reference, live_dev_workspace):
    client = studio(**LIVE)
    d = make_draft(client)
    assert d["adCount"] == 1 and d["extraAds"] == [] and d["existingTarget"] is None and "ads" not in d["payload"]


# ------------------------------------------------------------------------------------------------ add to an existing ad set
def test_listing_targets_reads_the_sync_not_meta(studio, live_dev_workspace, synced):
    meta = AdSetMeta()
    client = studio(meta=meta, **LIVE)
    r = client.get(api("/ads/studio/existing-targets"))
    assert r.status_code == 200, r.text
    camp = r.json()["campaigns"][0]
    assert camp["id"] == CAMPAIGN and camp["owner"] == "external" and camp["createAllowed"] is False
    assert camp["adSets"][0] == {**camp["adSets"][0], "id": AD_SET, "activeAds": 1, "dailyBudget": 1000}
    assert r.json()["externalAdsControl"] == "off" and not meta.requests


def test_reading_the_ad_set_is_live_and_read_only(studio, live_dev_workspace, synced):
    meta = AdSetMeta()
    client = studio(meta=meta, **LIVE)
    r = client.get(api(f"/ads/studio/existing-targets/{AD_SET}"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["sharedDailyBudget"], body["budgetLevel"], body["budgetKind"], body["activeAds"]) == (1000, "ad_set", "daily", 1)
    assert body["supported"] is True and body["promotedObject"] == {"pixel_id": "pixel_1", "custom_event_type": "LEAD"}
    assert body["specialAdCategories"] == ["NONE"] and body["createAllowed"] is False and body["externalAdsControl"] == "off"
    assert meta.requests and all(m == "GET" for m, *_ in meta.requests)
    assert client.get(api("/ads/studio/existing-targets/999")).status_code == 404  # not a synced ad set of this workspace


def test_the_demo_workspace_never_reads_meta_for_an_ad_set(studio, synced):
    meta = AdSetMeta()
    client = studio(meta=meta, **LIVE)  # the seeded dev workspace is a demonstration workspace
    r = client.get(api(f"/ads/studio/existing-targets/{AD_SET}"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace"
    r = client.post(api("/ads/studio/drafts/existing"), json={"campaignId": CAMPAIGN, "adSetId": AD_SET, "ads": [copy_in(1)]})
    assert r.status_code == 409 and not meta.requests


@pytest.mark.parametrize("control", ["off", "pause_only"])
def test_adding_ads_needs_full_external_control(studio, live_dev_workspace, synced, connection, control):
    set_control(connection, control)
    meta = AdSetMeta()
    client = studio(meta=meta, **LIVE)
    d = ready_existing(client)
    assert d["existingTarget"]["createAllowed"] is False and d["canPublish"] is False
    r = client.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "external_not_allowed", r.text
    assert r.json()["error"]["details"]["action"] == "create_ad" and "Full" in r.json()["error"]["message"]
    assert not posts(meta)


def test_adding_ads_to_an_existing_ad_set_with_full_control(studio, live_dev_workspace, synced, connection):
    set_control(connection, "full")
    meta = AdSetMeta()
    client = studio(meta=meta, **LIVE)
    d = ready_existing(client, ads=(1, 2))
    target = d["existingTarget"]
    assert (target["sharedDailyBudget"], target["activeAds"], target["newAds"], target["adsAfter"]) == (1000, 1, 2, 3)
    assert target["createAllowed"] is True and d["canPublish"] is True and d["targeting"]["dailyBudget"] == 1000
    assert d["editOptions"]["reason"] in ("not_published", "existing_ad_set")
    r = client.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 200 and r.json()["status"] == "built", r.text
    out = r.json()
    sent = posts(meta)
    assert [p for p, _b in sent] == ["act_42/adimages", "act_42/adcreatives", "act_42/ads", "act_42/adcreatives", "act_42/ads"]
    assert {b["adset_id"] for p, b in sent if p == "act_42/ads"} == {AD_SET} and {b["status"] for p, b in sent if p == "act_42/ads"} == {"PAUSED"}
    assert not [p for p, _b in sent if p in (AD_SET, CAMPAIGN)]  # the ad set and campaign are never written
    assert "campaignId" not in out["metaIds"] or out["metaIds"]["campaignId"] is None
    assert out["metaIds"]["adId"] == "new_ads_1" and out["extraAds"][0]["adId"] == "new_ads_2"
    assert out["canActivate"] is True and out["editOptions"]["reason"] == "existing_ad_set" and out["copyBlocked"] == "existing_ad_set"
    # The ad set's budget is shared: starting the new ads confirms it and never changes it.
    set_limit(client, 1000)
    url = api(f"/ads/studio/drafts/{d['id']}")
    r = client.post(f"{url}/activate", json={"confirmDailyBudget": 400})
    assert r.status_code == 422 and r.json()["error"]["details"]["dailyBudget"] == 1000
    before = len(posts(meta))
    r = client.post(f"{url}/activate", json={"confirmDailyBudget": 1000})
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    assert [(p, b["status"]) for p, b in posts(meta)[before:]] == [("new_ads_1", "ACTIVE"), ("new_ads_2", "ACTIVE")]
    before = len(posts(meta))
    r = client.post(f"{url}/delivery", json={"status": "paused"})
    assert r.status_code == 200, r.text
    assert [(p, b["status"]) for p, b in posts(meta)[before:]] == [("new_ads_1", "PAUSED"), ("new_ads_2", "PAUSED")]
    r = client.patch(f"{url}/business-campaign", json={"dailyBudget": 500, "confirmDailyBudget": 500})
    assert r.status_code in (409, 422) and not [p for p, _b in posts(meta) if p in (AD_SET, CAMPAIGN)]
    with Session(bind=connection) as s:
        op = s.scalars(select(AdsOperation).where(AdsOperation.draft_id == d["id"], AdsOperation.operation == "publish")).one()
        assert op.request["target_ad_set_id"] == AD_SET and op.state == "confirmed"


def test_a_changed_ad_set_is_refused_before_anything_is_sent(studio, live_dev_workspace, synced, connection):
    set_control(connection, "full")
    meta = AdSetMeta()
    client = studio(meta=meta, **LIVE)
    d = ready_existing(client)
    meta.ad_set["daily_budget"] = "200000"  # someone raised the budget in Ads Manager after the review
    r = client.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "ad_set_changed", r.text
    assert not posts(meta)


def test_a_lead_form_ad_set_is_refused(studio, live_dev_workspace, synced, connection):
    set_control(connection, "full")
    meta = AdSetMeta(ad_set={"destination_type": "ON_AD", "optimization_goal": "LEAD_GENERATION", "promoted_object": {"page_id": "page_1"}})
    client = studio(meta=meta, **LIVE)
    assert client.get(api(f"/ads/studio/existing-targets/{AD_SET}")).json()["supported"] is False
    r = client.post(api("/ads/studio/drafts/existing"), json={"campaignId": CAMPAIGN, "adSetId": AD_SET, "ads": [copy_in(1)]})
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "does_not_fit"


def test_the_declaration_must_match_the_campaign(studio, live_dev_workspace, synced, connection):
    set_control(connection, "full")
    meta = AdSetMeta(campaign={"special_ad_categories": ["FINANCIAL_PRODUCTS_SERVICES"]})
    client = studio(meta=meta, **LIVE)
    d = existing_draft(client)
    client.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    declare(client, d["id"])  # NONE, but the campaign is financial
    r = client.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 422 and r.json()["error"]["details"]["reason"] == "category_mismatch", r.text
    assert not posts(meta)


def test_four_ads_warning(studio, live_dev_workspace, synced, connection):
    meta = AdSetMeta(ads=[{"id": str(900 + i), "effective_status": "ACTIVE"} for i in range(3)])
    client = studio(meta=meta, **LIVE)
    d = existing_draft(client, ads=(1, 2))
    assert d["existingTarget"]["overRecommended"] is True and d["existingTarget"]["adsAfter"] == 5
    assert any("more than 4" in n for n in d["notes"])
    r = client.post(api("/ads/studio/drafts/existing"), json={"campaignId": CAMPAIGN, "adSetId": AD_SET,
                                                              "ads": [copy_in(i) for i in (1, 2, 3, 4, 5)]})
    assert r.status_code == 422  # at most 4 new ads


def test_permissions_and_read_only_mode(studio, client_as, live_dev_workspace, synced, connection, viewer_client):
    set_control(connection, "full")
    meta = AdSetMeta()
    body = {"campaignId": CAMPAIGN, "adSetId": AD_SET, "ads": [copy_in(1)]}
    assert viewer_client.post(api("/ads/studio/drafts/existing"), json=body).status_code == 403
    owner = studio(meta=meta, **LIVE)
    d = ready_existing(owner)
    editor = studio("usr-ananya", meta=meta, **LIVE)
    assert editor.post(api(f"/ads/studio/drafts/{d['id']}/publish")).status_code == 403  # needs ads:manage
    read_only = studio(meta=meta, nadia_integration_mode="read_only", **LIVE)
    r = read_only.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "integration_read_only", r.text
    assert not posts(meta)


def test_the_parent_campaign_never_becomes_a_nadia_object(studio, live_dev_workspace, synced, connection):
    set_control(connection, "full")
    meta = AdSetMeta()
    client = studio(meta=meta, **LIVE)
    d = ready_existing(client)
    assert client.post(api(f"/ads/studio/drafts/{d['id']}/publish")).status_code == 200
    with Session(bind=connection) as s:
        draft = s.get(AdsStudioDraft, d["id"])
        assert "campaign_id" not in draft.meta_ids and "ad_set_id" not in draft.meta_ids and multi.is_existing(draft)
    set_control(connection, "off")
    with Session(bind=connection) as s:
        from app.core.tenancy import bind_workspace

        bind_workspace(s, DEV_WORKSPACE)
        assert write_policy.classify(s, campaign_id=CAMPAIGN) == "external"
    r = client.post(api(f"/ads/studio/drafts/{d['id']}/delivery"), json={"status": "active", "confirmDailyBudget": 1000})
    assert r.status_code in (409, 422)  # with control off the new ads cannot be started either
    assert not [p for p, _b in posts(meta) if p.startswith("new_ads")]
