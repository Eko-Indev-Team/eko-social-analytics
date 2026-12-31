"""Unified Facebook + Instagram, Part A (docs/UNIFIED_PLATFORM_PLAN.md): the migration, campaign platforms, Ad Studio
platform / lead-form publishing (simulated Meta), Meta lead platforms, ``GET /leads/unified`` and ``GET /dashboard/summary``.
Synthetic data only; no network."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from alembic import command
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import AdsLead, AdsStudioDraft, Campaign, InstagramAccountInsight, InstagramConnection
from app.services import unified
from app.services.ads.meta import all_ads
from app.services.ads.studio import leadform

from .conftest import DEV_WORKSPACE, alembic_config, api, migrate_and_seed
from .test_ads_core_sync import FakeMeta as AdsFakeMeta, meta_lead, run_sync
from .test_ads_studio_api import LIVE, declare, make_draft, reference, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import PNG, FakeMeta
from .test_isolation import other_workspace  # noqa: F401 — imported fixture

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

PRIVACY = "https://eko.example/privacy"
FB_ONLY = {"eko-kiosk-festival-drive", "micro-atm-awareness-push"}
BOTH = {"sbi-csp-mitra-recruitment", "digital-banking-awareness", "rural-banking-access"}
IG_ONLY = {"sbi-csp-october", "financial-literacy-week"}


def new_campaign(client, **over):
    body = {"name": "Unified test campaign", "objective": "Lead Generation", "status": "draft", **over}
    return client.post(api("/campaigns"), json=body)


# ===================================================================================== migration
def test_migration_adds_and_removes_the_platform_columns(engine, db_url):
    """Down to the previous revision and back up (re-seeds afterwards for later tests)."""
    cfg = alembic_config(db_url)
    try:
        command.downgrade(cfg, "fafb675e9ba0")
        cols = {t: {c["name"]: c for c in inspect(engine).get_columns(t)} for t in ("campaigns", "ads_studio_drafts", "ads_leads")}
        assert "platform" not in cols["campaigns"] and "studio_draft_id" not in cols["campaigns"]
        assert "platform" not in cols["ads_studio_drafts"] and "campaign_id" not in cols["ads_studio_drafts"]
        assert "platform" not in cols["ads_leads"]
        # Seeded Facebook-only campaigns have no Instagram account, so account_id stays nullable instead of losing them.
        assert cols["campaigns"]["account_id"]["nullable"] is True
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM campaigns")).scalar() == 7

        command.upgrade(cfg, "head")
        cols = {c["name"]: c for c in inspect(engine).get_columns("campaigns")}
        assert cols["account_id"]["nullable"] is True and cols["studio_draft_id"]["nullable"] is True
        with engine.begin() as conn:
            # Existing rows default to Instagram (every campaign before this change was an Instagram planning record).
            assert set(conn.execute(text("SELECT DISTINCT platform FROM campaigns")).scalars()) == {"instagram"}
            with pytest.raises(Exception):  # noqa: B017 - the check constraint rejects unknown platforms
                with conn.begin_nested():
                    conn.execute(text("UPDATE campaigns SET platform = 'tiktok'"))
            draft_platform = {c["name"]: c for c in inspect(engine).get_columns("ads_studio_drafts")}["platform"]
            assert "both" in str(draft_platform["default"])
    finally:
        migrate_and_seed(engine, db_url)


def test_full_downgrade_without_facebook_only_campaigns_restores_not_null(engine, db_url):
    cfg = alembic_config(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM campaigns WHERE account_id IS NULL"))
        command.downgrade(cfg, "fafb675e9ba0")
        assert {c["name"]: c for c in inspect(engine).get_columns("campaigns")}["account_id"]["nullable"] is False
        command.upgrade(cfg, "head")
    finally:
        migrate_and_seed(engine, db_url)


# ===================================================================================== campaigns
def test_seeded_campaigns_carry_a_platform_and_the_filter_matches_both(client):
    rows = client.get(api("/campaigns")).json()
    by_id = {c["id"]: c for c in rows}
    assert {c["platform"] for c in rows} == {"facebook", "instagram", "both"}
    assert all(by_id[i]["accountId"] is None for i in FB_ONLY) and all(by_id[i]["accountId"] for i in BOTH | IG_ONLY)
    assert all("studioDraftId" not in c for c in rows)  # absent until a draft is linked
    ids = lambda p: {c["id"] for c in client.get(api(f"/campaigns?platform={p}")).json()}  # noqa: E731
    assert ids("facebook") == FB_ONLY | BOTH
    assert ids("instagram") == IG_ONLY | BOTH
    assert ids("both") == BOTH
    assert ids("all") == set(by_id)
    assert client.get(api("/campaigns?platform=tiktok")).status_code == 422


def test_create_and_patch_campaign_platform(client):
    fb = new_campaign(client, platform="facebook", accountId="acc-ekoindia")
    assert fb.status_code == 201, fb.text
    assert fb.json()["platform"] == "facebook" and fb.json()["accountId"] is None  # a Facebook-only campaign has no IG account
    assert new_campaign(client, platform="instagram").status_code == 422  # Instagram needs an account
    legacy = new_campaign(client, accountId="acc-ekoindia").json()
    assert legacy["platform"] == "instagram" and legacy["accountId"] == "acc-ekoindia"  # omitted platform = the old Instagram flow

    cid = fb.json()["id"]
    assert client.patch(api(f"/campaigns/{cid}"), json={"platform": "both"}).status_code == 422  # still no account
    both = client.patch(api(f"/campaigns/{cid}"), json={"platform": "both", "accountId": "acc-ekoindia"})
    assert both.status_code == 200 and both.json()["platform"] == "both" and both.json()["accountId"] == "acc-ekoindia"
    back = client.patch(api(f"/campaigns/{cid}"), json={"platform": "facebook"}).json()
    assert back["platform"] == "facebook" and back["accountId"] is None
    assert client.patch(api("/campaigns/sbi-csp-october"), json={"platform": "facebook"}).status_code == 409  # active campaign
    assert client.patch(api(f"/campaigns/{cid}"), json={"platform": None}).status_code == 422


def test_viewer_cannot_create_campaigns(viewer_client):
    assert new_campaign(viewer_client, platform="facebook").status_code == 403


# ===================================================================================== Ad Studio
def test_draft_links_to_its_campaign_and_inherits_the_platform(studio, reference):
    owner = studio()
    cmp = new_campaign(owner, platform="facebook").json()
    d = make_draft(owner, campaignId=cmp["id"])
    assert d["platform"] == "facebook" and d["campaignId"] == cmp["id"] and d["destinationType"] == "website"
    assert owner.get(api(f"/campaigns/{cmp['id']}")).json()["studioDraftId"] == d["id"]
    listed = owner.get(api(f"/ads/studio/drafts?campaignId={cmp['id']}")).json()
    assert [x["id"] for x in listed] == [d["id"]] and listed[0]["platform"] == "facebook"
    assert [x["id"] for x in owner.get(api("/ads/studio/drafts?platform=instagram")).json()] == []
    assert owner.post(api("/ads/studio/drafts"), json={**_body(), "campaignId": "cmp-missing"}).status_code == 422
    assert owner.delete(api(f"/ads/studio/drafts/{d['id']}")).status_code == 204
    assert "studioDraftId" not in owner.get(api(f"/campaigns/{cmp['id']}")).json()  # ON DELETE SET NULL


def _body(**over):
    from .test_ads_studio_api import draft_body

    return draft_body(**over)


@pytest.mark.parametrize("platform,expected", [("facebook", ["facebook"]), ("instagram", ["instagram"]), ("both", ["facebook", "instagram"])])
def test_dry_run_payload_honours_the_platform(studio, reference, platform, expected):
    owner = studio()
    d = make_draft(owner, platform=platform)
    assert d["platform"] == platform
    assert d["payload"]["ad_set"]["targeting"]["publisher_platforms"] == expected
    assert d["payload"]["ad_creative"]["object_story_spec"]["link_data"]["link"] == "https://kiosk.eko.in/signup"
    assert "lead_form" not in d["payload"] and d["leadForm"] is None and d["brief"]["destination"] == "website"


def test_lead_form_draft_payload_and_qualification_mapping(studio, reference):
    owner = studio()
    opts = owner.get(api("/ads/studio/options")).json()
    default = opts["defaults"]["leadForm"]
    assert [q["key"] for q in default["questions"]] == ["full_name", "phone", "pincode", "education", "can_invest", "esaf_interest"]
    assert default["qualificationMapping"] == {"pincode": "pincode", "education": "education", "canInvest": "can_invest", "esaf": "esaf_interest"}
    assert opts["capabilities"]["facebookPage"] is None and opts["platforms"] == ["facebook", "instagram", "both"]

    d = make_draft(owner, platform="facebook", brief={"destination": "lead_form"}, leadForm={**default, "privacyPolicyUrl": PRIVACY})
    assert d["destinationType"] == "lead_form" and d["destination"]["type"] == "lead_form" and d["brief"]["destination"] == "lead_form"
    assert d["leadForm"]["privacyPolicyUrl"] == PRIVACY and d["leadForm"]["qualificationMapping"]["canInvest"] == "can_invest"
    p = d["payload"]
    assert p["campaign"]["objective"] == "OUTCOME_LEADS"
    assert p["ad_set"]["optimization_goal"] == "LEAD_GENERATION" and p["ad_set"]["destination_type"] == "ON_AD"
    assert p["ad_set"]["targeting"]["publisher_platforms"] == ["facebook"]
    link = p["ad_creative"]["object_story_spec"]["link_data"]
    assert link["link"] == "http://fb.me/" and link["call_to_action"]["value"] == {"lead_gen_form_id": "<lead form id from Meta>"}
    form = p["lead_form"]
    assert [q["type"] for q in form["questions"]] == ["FULL_NAME", "PHONE", "ZIP", "CUSTOM", "CUSTOM", "CUSTOM"]
    edu = form["questions"][3]
    assert edu["label"] == "Highest education" and [o["value"] for o in edu["options"]][-1] == "Post-graduate"
    assert form["privacy_policy"]["url"] == PRIVACY and "url_tags" not in p["ad"]

    # Without a form spec the default questions are used; a lead form without the ESAF question is flagged.
    plain = make_draft(owner, brief={"destination": "lead_form"})
    assert len(plain["leadForm"]["questions"]) == 6 and any("privacy policy" in n for n in plain["notes"])
    short = make_draft(owner, brief={"destination": "lead_form"}, leadForm={**default, "questions": default["questions"][:4]})
    assert short["leadForm"]["qualificationMapping"]["esaf"] is None and any("ESAF" in n for n in short["notes"])
    bad = owner.post(api("/ads/studio/drafts"), json=_body(brief={"destination": "lead_form"}, leadForm={**default, "questions": [
        {"key": "x", "type": "custom", "label": "Pick one", "options": ["only"]}]}))
    assert bad.status_code == 422


@pytest.mark.parametrize("platform,expected", [("facebook", ["facebook"]), ("instagram", ["instagram"]), ("both", ["facebook", "instagram"])])
def test_live_publish_sends_the_platform_to_meta(live_dev_workspace, studio, reference, platform, expected):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = make_draft(admin, platform=platform)
    admin.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    declare(admin, d["id"])
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 200, r.text
    bodies = {x[1]: x[2] for x in meta.requests if x[0] == "POST"}
    assert bodies["act_42/adsets"]["targeting"]["publisher_platforms"] == expected
    assert bodies["act_42/adcreatives"]["object_story_spec"]["page_id"] == "page_1"
    assert "instagram_user_id" not in bodies["act_42/adcreatives"]["object_story_spec"]  # server token: the Page's Instagram
    assert "page_1/leadgen_forms" not in bodies and r.json()["metaIds"].get("leadFormId") is None


def test_live_lead_form_publish_creates_the_form_first(live_dev_workspace, studio, reference):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    form = admin.get(api("/ads/studio/options")).json()["defaults"]["leadForm"]
    d = make_draft(admin, platform="both", brief={"destination": "lead_form"}, leadForm={**form, "privacyPolicyUrl": PRIVACY})
    admin.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    declare(admin, d["id"])
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "built" and out["metaIds"]["leadFormId"] == "id_leadgen_forms"
    paths = [x[1] for x in meta.requests if x[0] == "POST"]
    assert paths == ["page_1/leadgen_forms", "act_42/campaigns", "act_42/adsets", "act_42/adimages", "act_42/adcreatives", "act_42/ads"]
    bodies = {x[1]: x[2] for x in meta.requests if x[0] == "POST"}
    assert "page_id" not in bodies["page_1/leadgen_forms"] and bodies["page_1/leadgen_forms"]["privacy_policy"]["url"] == PRIVACY
    assert bodies["act_42/campaigns"]["objective"] == "OUTCOME_LEADS"
    assert bodies["act_42/adsets"]["promoted_object"] == {"page_id": "page_1"} and bodies["act_42/adsets"]["destination_type"] == "ON_AD"
    cta = bodies["act_42/adcreatives"]["object_story_spec"]["link_data"]["call_to_action"]
    assert cta["value"] == {"lead_gen_form_id": "id_leadgen_forms"}
    assert out["payload"]["lead_form"]["page_id"] == "page_1"


def test_lead_form_publish_without_privacy_link_is_not_configured(live_dev_workspace, studio, reference):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = make_draft(admin, brief={"destination": "lead_form"})
    admin.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    declare(admin, d["id"])
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_configured"
    assert r.json()["error"]["details"]["missing"] == ["META_ADS_LEAD_FORM_PRIVACY_URL"]
    assert meta.requests == []  # nothing was sent

    configured = studio("usr-rahul", meta=meta, meta_ads_lead_form_privacy_url=PRIVACY, **LIVE)
    assert configured.post(api(f"/ads/studio/drafts/{d['id']}/publish")).status_code == 200
    assert {x[1]: x[2] for x in meta.requests}["page_1/leadgen_forms"]["privacy_policy"]["url"] == PRIVACY


def test_lead_form_publish_needs_the_page(live_dev_workspace, studio, reference):
    no_page = {**LIVE, "meta_ads_page_id": None}
    admin = studio("usr-rahul", meta=FakeMeta(), **no_page)
    d = make_draft(admin, brief={"destination": "lead_form"}, leadForm={**leadform_default(), "privacyPolicyUrl": PRIVACY})
    admin.put(api(f"/ads/studio/drafts/{d['id']}/image"), content=PNG, headers={"content-type": "image/png"})
    declare(admin, d["id"])
    r = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert r.status_code == 409 and "META_ADS_PAGE_ID" in r.json()["error"]["details"]["missing"]


def leadform_default() -> dict:
    spec = leadform.default_spec()
    return {"intro": spec["intro"], "questions": spec["questions"], "privacyPolicyUrl": "", "thankYouText": spec["thank_you_text"]}


# ================================================================================== lead platforms
@pytest.fixture
def ws_db(connection):
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    bind_workspace(session, DEV_WORKSPACE)
    yield session
    session.close()


def platform_meta() -> AdsFakeMeta:
    meta = AdsFakeMeta()
    platforms = {"9004": "fb", "9002": "ig", "9001": None}
    for lead in meta.leads:
        if platforms.get(lead["id"]):
            lead["platform"] = platforms[lead["id"]]
    return meta


def test_meta_lead_platform_is_mapped():
    assert [all_ads.lead_platform(v) for v in ("fb", "ig", "FB", "facebook", None, "", "messenger")] == [
        "facebook", "instagram", "facebook", "facebook", None, None, None]
    assert "platform" in all_ads.LEAD_FIELDS.split(",")


def test_sync_stores_the_lead_platform_and_keeps_it(ws_db, db_url):
    meta = platform_meta()
    run_sync(ws_db, db_url, meta)
    leads = {lead.meta_lead_id: lead for lead in ws_db.scalars(select(AdsLead))}
    assert (leads["9004"].platform, leads["9002"].platform, leads["9001"].platform) == ("facebook", "instagram", None)
    for lead in meta.leads:
        lead.pop("platform", None)
    run_sync(ws_db, db_url, meta)  # Meta says nothing this time: what we knew is kept
    ws_db.expire_all()
    assert ws_db.scalar(select(AdsLead.platform).where(AdsLead.meta_lead_id == "9004")) == "facebook"


def test_studio_lead_form_answers_feed_the_qualification_fields(ws_db, db_url):
    spec = leadform.normalize(leadform_default(), fallback_privacy_url=PRIVACY)
    labels = {q["key"]: q["label"] for q in spec["questions"]}
    # Synthetic form "F1" built by Ad Studio: NADIA's question keys and labels (the investment label has no
    # "invest minimum" marker, so only the key mapping can find it).
    ws_db.add(AdsStudioDraft(id="ads_00f1", workspace_id=DEV_WORKSPACE, mode="live", status="built", platform="facebook",
                             brief={"destination": {"type": "lead_form", "url": "https://kiosk.eko.in/signup", "lead_form": spec}},
                             meta_ids={"lead_form_id": "F1"}))
    ws_db.flush()
    meta = AdsFakeMeta()
    import tests.test_ads_core_sync as core_sync

    questions = [{"key": q["key"], "label": q["label"]} for q in spec["questions"] if q["type"] == "custom"] + [
        {"key": "full_name", "label": "Full name"}, {"key": "phone_number", "label": "Phone number"}, {"key": "zip", "label": "Post code"}]
    original = core_sync.QUESTIONS
    core_sync.QUESTIONS = questions
    try:
        def lead(lead_id, created, pin, invest, edu, esaf):
            values = {"full_name": f"Test Person {lead_id}", "phone_number": "+910000001234", "zip": pin, "can_invest": invest,
                      "education": edu, "esaf_interest": esaf}
            return {"id": lead_id, "created_time": created, "platform": "fb", "field_data": [{"name": k, "values": [v]} for k, v in values.items()]}

        meta.leads = [lead("9004", "2026-09-04T10:00:00+0000", "400001", "Yes", "12th or Intermediate", "No"),
                      lead("9002", "2026-09-02T10:00:00+0000", "110001", "Yes", "Post-graduate", "No"),
                      lead("9001", "2026-09-01T10:00:00+0000", "560001", "No", "Graduate", "Yes")]
        run_sync(ws_db, db_url, meta)
    finally:
        core_sync.QUESTIONS = original
    leads = {lead.meta_lead_id: lead for lead in ws_db.scalars(select(AdsLead))}
    assert leads["9002"].can_invest is True and leads["9002"].education_ok is True and leads["9002"].qualification_status == "sbi_strong"
    assert leads["9001"].can_invest is False and leads["9001"].esaf_response == "yes" and leads["9001"].qualification_status == "esaf_strong"
    assert leads["9004"].education_level == "12th / Intermediate"
    assert labels["can_invest"] in leads["9002"].answers


def test_qualify_lead_reads_studio_labels_before_markers():
    markers = all_ads.Markers()
    answers = {"Can you invest ₹3–5 lakh?": "Yes", "Highest education": "Graduate"}
    lead = {"submitted_pincode": "110001", "answers": answers}
    all_ads.qualify_lead(lead, {"110001"}, markers)
    assert lead["can_invest"] is None  # the label has no "invest minimum" marker
    all_ads.qualify_lead(lead, {"110001"}, markers, field_labels={"can_invest": "Can you invest ₹3–5 lakh?"})
    assert lead["can_invest"] is True and lead["qualification_status"] == "sbi_strong"


# ==================================================================================== /leads/unified
@pytest.fixture
def ad_leads(connection, db_url):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        bind_workspace(db, DEV_WORKSPACE)
        run_sync(db, db_url, platform_meta())
        db.commit()


def test_unified_leads_counts_masking_and_filters(client, viewer_client, ad_leads):
    body = client.get(api("/leads/unified")).json()
    ig_count = sum(1 for i in body["items"] if i["kind"] == "instagram")
    assert ig_count == 10 and body["total"] == 13
    # 10 Instagram leads + 1 Instagram lead-form lead; Facebook = 1 Facebook lead-form lead + 1 whose platform Meta did not
    # report (counted under Facebook, the ads run from the Bank Sakhi Facebook Page).
    assert body["counts"] == {"all": 13, "facebook": 2, "instagram": 11, "kiosk": 0}
    assert body["attributionCounts"] == {"facebookExact": 1, "facebookTagged": 0, "facebookUnrecorded": 1, "facebookOrganic": 0, "instagramExact": 1,
                                         "instagramTagged": 0, "instagramOrganic": 10, "kioskMeta": 0, "kioskOther": 0}
    fb = client.get(api("/leads/unified?platform=facebook")).json()
    assert fb["total"] == 2 and fb["counts"]["all"] == 13
    item = next(i for i in fb["items"] if i["id"] == "ad:9004")
    assert item["id"] == "ad:9004" and item["kind"] == "ad" and item["platform"] == "facebook" and item["sourceLabel"] == "Facebook lead form"
    assert item["name"] == "Test Person 9004" and item["phoneMasked"].endswith("9004") and "+91" not in item["phoneMasked"]
    # Unit 9 (P1-17): ad leads now have the follow-up status (new by default), the server-side origin and attribution.
    assert item["pincode"] == "400001" and item["status"] == "new" and item["createdAt"].startswith("2026-09-04")
    assert set(item) == {"id", "kind", "platform", "name", "phoneMasked", "location", "pincode", "sourceLabel", "campaignId", "campaignName",
                         "adName", "createdAt", "status", "qualificationStatus", "attribution", "esafResponse", "educationOk", "origin",
                         "assignable", "assigneeMemberId", "assigneeName", "workflowVersion", "metaCampaignId", "metaAdsetId",
                         "campaignAttribution"}
    assert item["attribution"]["certainty"] == "exact" and item["attribution"]["countedUnder"] == "facebook"
    assert item["origin"] == "ad_form" and item["assignable"] is True and item["workflowVersion"] == 0
    ig = client.get(api("/leads/unified?platform=instagram")).json()
    assert ig["total"] == 11 and {i["sourceLabel"] for i in ig["items"]} >= {"Instagram comment", "Instagram lead form"}
    unknown = next(i for i in body["items"] if i["id"] == "ad:9001")
    assert unknown["platform"] is None and unknown["sourceLabel"] == "Meta lead form"
    assert unknown["attribution"]["countedUnder"] == "facebook" and unknown["attribution"]["certainty"] == "unrecorded"
    assert "not recorded" in unknown["attribution"]["chip"]

    # Viewers see ad leads masked (no name) and cannot search by name or phone.
    masked = next(i for i in viewer_client.get(api("/leads/unified?platform=facebook")).json()["items"] if i["id"] == "ad:9004")
    assert masked["name"] is None and masked["phoneMasked"] == item["phoneMasked"]
    assert viewer_client.get(api("/leads/unified?q=Test Person 9004")).json()["total"] == 0
    assert client.get(api("/leads/unified?q=Test Person 9004")).json()["total"] == 1

    # Filters and paging.
    new = client.get(api("/leads/unified?status=new&pageSize=200")).json()
    assert new["total"] >= 1 and all(i["status"] == "new" for i in new["items"])
    assert {i["kind"] for i in new["items"]} == {"instagram", "ad"}  # ad leads have a status since Unit 9
    q = client.get(api("/leads/unified?qualification=sbi_strong")).json()
    assert all(i["qualificationStatus"] == "sbi_strong" for i in q["items"]) and "ad:9002" in {i["id"] for i in q["items"]}
    paged = client.get(api("/leads/unified?page=3&pageSize=5")).json()
    assert len(paged["items"]) == 3 and paged["total"] == 13 and paged["page"] == 3 and paged["pageSize"] == 5
    order = [i["createdAt"] for i in body["items"]]
    assert order == sorted(order, reverse=True)
    assert client.get(api("/leads/unified?platform=both")).status_code == 422
    assert client.get(api("/leads/unified?pageSize=500")).status_code == 422


def test_unified_leads_show_the_recorded_esaf_answer(client, ad_leads):
    """Found by the E2E suite (Unit 7): an answer saved from the Leads table must still be shown there after a reload."""
    before = next(i for i in client.get(api("/leads/unified?platform=facebook")).json()["items"] if i["id"] == "ad:9004")
    assert before["esafResponse"] is None
    assert client.patch(api("/ads/leads/9004"), json={"esafResponse": "yes"}).status_code == 200
    after = next(i for i in client.get(api("/leads/unified?platform=facebook")).json()["items"] if i["id"] == "ad:9004")
    assert after["esafResponse"] == "yes"


def test_unified_leads_unchecked_filter_returns_only_unassessed_leads(client, ad_leads):
    """P0-8: the Leads page's "Not checked" filter sends qualification=unchecked; it used to be rejected with 422."""
    body = client.get(api("/leads/unified?pageSize=200")).json()
    expected = {i["id"] for i in body["items"] if not i["qualificationStatus"]}
    response = client.get(api("/leads/unified?qualification=unchecked&pageSize=200"))
    assert response.status_code == 200
    unchecked = response.json()
    assert {i["id"] for i in unchecked["items"]} == expected and unchecked["total"] == len(expected)
    assert all(not i["qualificationStatus"] for i in unchecked["items"])
    assert expected and len(expected) < body["total"]  # the fixture has both assessed and unassessed leads
    assert client.get(api("/leads/unified?qualification=bogus")).status_code == 422


def test_unified_ad_lead_links_to_its_nadia_campaign(client, ad_leads, connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(AdsStudioDraft(id="ads_00aa", workspace_id=DEV_WORKSPACE, mode="live", status="built", platform="both",
                             campaign_id="rural-banking-access", meta_ids={"campaign_id": "1002"}))
        s.commit()
    items = {i["id"]: i for i in client.get(api("/leads/unified")).json()["items"]}
    assert items["ad:9004"]["campaignId"] == "rural-banking-access" and items["ad:9004"]["campaignName"] == "Rural Banking Access"
    assert items["ad:9002"]["campaignId"] is None and items["ad:9002"]["campaignName"] == "Narrow"  # Meta's campaign name


def test_unified_leads_are_workspace_scoped(client, client_as, other_workspace, ad_leads):
    ids = {i["id"] for i in client.get(api("/leads/unified?pageSize=200")).json()["items"]}
    assert "ig:lead-other" not in ids
    bob = client_as("mem-bob", workspace_id=other_workspace, user_id="usr_bob")
    other = bob.get(api("/leads/unified")).json()
    assert [i["id"] for i in other["items"]] == ["ig:lead-other"] and other["counts"] == {"all": 1, "facebook": 0, "instagram": 1, "kiosk": 0}


def test_unified_leads_and_summary_need_a_session(anon_client):
    assert anon_client.get(api("/leads/unified")).status_code == 401
    assert anon_client.get(api("/dashboard/summary")).status_code == 401


# ================================================================================ /dashboard/summary
KPI_KEYS = {"reach", "impressions", "engagementRate", "leads", "qualifiedLeads", "adSpendInr", "costPerLeadInr", "followers", "adLeads",
            "websiteSignups", "costPerSignupInr"}  # adLeads: X-3


def test_summary_with_no_sources_is_null_not_zero(empty_client):
    body = empty_client.get(api("/dashboard/summary")).json()
    assert body["sources"] == {"instagram": False, "facebookAds": False, "facebookPage": False}
    assert set(body["kpis"]) == KPI_KEYS and set(body["byPlatform"]) == {"facebook", "instagram"}
    assert all(v is None for v in body["byPlatform"]["facebook"].values())
    ig = body["byPlatform"]["instagram"]
    assert ig["leads"] == 0 and ig["qualifiedLeads"] == 0  # NADIA's own (empty) lead list is a real count
    assert all(ig[k] is None for k in KPI_KEYS - {"leads", "qualifiedLeads"})


def test_summary_from_seeded_leads_only(client):
    body = client.get(api("/dashboard/summary?platform=instagram")).json()
    assert body["platform"] == "instagram" and body["sources"]["instagram"] is False and body["sources"]["facebookAds"] is False
    assert body["kpis"] == body["byPlatform"]["instagram"] and body["kpis"]["leads"] == 10 and body["kpis"]["reach"] is None
    assert client.get(api("/dashboard/summary?platform=both")).status_code == 422


BREAKDOWN = [
    {"publisher_platform": "facebook", "platform_position": "feed", "impressions": "600", "reach": "500", "spend": "60", "clicks": "12"},
    {"publisher_platform": "messenger", "platform_position": "inbox", "impressions": "100", "reach": "50", "spend": "10", "clicks": "1"},
    {"publisher_platform": "audience_network", "platform_position": "an", "impressions": "100", "reach": "50", "spend": "5", "clicks": "2"},
    {"publisher_platform": "instagram", "platform_position": "stream", "impressions": "400", "reach": "300", "spend": "40", "clicks": "8"},
]


@pytest.fixture
def split_ads(connection, db_url):
    """Mocked Meta sync whose publisher_platform breakdown has Facebook, Messenger, Audience Network and Instagram rows,
    plus a connected Instagram account with synced 28-day totals."""
    meta = platform_meta()
    original = meta.__call__

    def with_platform_breakdown(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/insights") and request.url.params.get("breakdowns", "").startswith("publisher_platform"):
            return httpx.Response(200, json={"data": BREAKDOWN})
        return original(request)

    from app.services.ads import sync
    from app.services.ads.meta.client import MetaAdsClient

    from .test_ads_core_sync import ads_settings

    now = datetime.now(timezone.utc)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        bind_workspace(db, DEV_WORKSPACE)
        settings = ads_settings(db_url)
        with MetaAdsClient(settings, transport=httpx.MockTransport(with_platform_breakdown), sleep=lambda _s: None) as c:
            sync.run_meta_sync(db, settings, c)
        db.add(InstagramConnection(id="igc_00dash01", workspace_id=DEV_WORKSPACE, ig_user_id="901", username="dash_test", status="connected",
                                   granted_scopes=["instagram_business_basic"], connected_at=now, followers_count=1200))
        db.flush()
        for metric, value in (("reach", 2000), ("views", 5000), ("total_interactions", 100)):
            db.add(InstagramAccountInsight(workspace_id=DEV_WORKSPACE, connection_id="igc_00dash01", metric=metric, metric_type="total_value",
                                           period="day", range_start=now - timedelta(days=28), range_end=now, value=value, status="ok",
                                           captured_at=now, api_version="v26.0"))
        db.commit()


def test_platform_split_unit():
    from app.services.ads import platform_split

    out = platform_split.split([("a1", {"platform": BREAKDOWN}), ("a2", {"platform": BREAKDOWN[:1]})],
                               {"a1": {"facebook": 1, "instagram": 2}, "a2": {"facebook": 1}, "a3": {"facebook": 9}})
    # M-16: Facebook reach came from four placement rows of two ads, so it is not added up; Instagram's from one row.
    assert out["facebook"] == {"spend": 135, "impressions": 1400, "reach": None, "clicks": 27, "ctr": 1.93, "leads": 2, "cpl": 67.5}
    assert out["instagram"] == {"spend": 40, "impressions": 400, "reach": 300, "clicks": 8, "ctr": 2.0, "leads": 2, "cpl": 20}
    empty = platform_split.split([], {})
    assert empty["instagram"] == {"spend": 0, "impressions": 0, "reach": None, "clicks": 0, "ctr": None, "leads": 0, "cpl": None}


def test_summary_with_ads_instagram_and_no_facebook_page(client, split_ads, monkeypatch):
    monkeypatch.setitem(sys.modules, "app.models.facebook", None)  # Part B absent: facebookPage false
    body = client.get(api("/dashboard/summary")).json()
    assert body["sources"] == {"instagram": True, "facebookAds": True, "facebookPage": False}
    fb, ig, total = body["byPlatform"]["facebook"], body["byPlatform"]["instagram"], body["kpis"]
    # 3 ads x the breakdown above (messenger + audience network count as Facebook); lead-form leads by Meta's platform
    # (9004 fb, 9002 ig, 9001 unknown, so only in "all"). M-16: ad reach from several ads is not added, so only the
    # Instagram account's organic reach remains in the reach figures.
    assert fb["adSpendInr"] == 225 and fb["reach"] is None and fb["impressions"] == 2400
    assert fb["leads"] == 1 and fb["costPerLeadInr"] == 225 and fb["followers"] is None and fb["engagementRate"] is None
    assert ig["reach"] == 2000 and ig["impressions"] == 5000 + 1200 and ig["engagementRate"] == 5.0 and ig["followers"] == 1200
    assert ig["leads"] == 10 + 1 and ig["adSpendInr"] == 120 and ig["costPerLeadInr"] == 120
    assert total["adSpendInr"] == 300 and total["leads"] == 10 + 3 and total["costPerLeadInr"] == 100  # all 3 ad leads, 300 INR
    assert total["reach"] == 2000 and total["followers"] == 1200 and total["engagementRate"] == 5.0
    assert any("no platform yet" in n for n in body["notes"])
    assert client.get(api("/dashboard/summary?platform=facebook")).json()["kpis"] == fb


def test_ads_list_detail_and_summary_split_cost_per_platform(split_ads, connection, db_url):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.main import create_app

    from .conftest import sign_in
    from .test_ads_core_sync import ads_settings

    app = create_app(ads_settings(db_url))
    app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    with TestClient(app) as c:
        owner = sign_in(app, c, connection, user_id="usr_test_usr-mansi")
        summary = owner.get(api("/ads/summary")).json()["byPlatform"]
        # M-16: reach from several ads or placements is not added up, so it is null here.
        # No website sign-ups in this fixture: 0 per platform, so no cost per sign-up (tests/test_signup_platform_split.py has them).
        assert summary["facebook"] == {"spend": 225, "impressions": 2400, "reach": None, "clicks": 45, "ctr": 1.88, "leads": 1, "cpl": 225,
                                       "websiteSignups": 0, "costPerSignup": None}
        assert summary["instagram"] == {"spend": 120, "impressions": 1200, "reach": None, "clicks": 24, "ctr": 2.0, "leads": 1, "cpl": 120,
                                        "websiteSignups": 0, "costPerSignup": None}
        assert summary["signupsPlatformUnknown"] == 0
        rows = {r["id"]: r for r in owner.get(api("/ads")).json()}
        assert rows["51002"]["byPlatform"]["facebook"] == {"spend": 75, "impressions": 800, "reach": None, "clicks": 15, "ctr": 1.88,
                                                           "leads": 1, "cpl": 75, "websiteSignups": 0, "costPerSignup": None}  # 9004 (fb); 9001 has no platform
        assert rows["51001"]["byPlatform"]["instagram"]["leads"] == 1 and rows["51001"]["byPlatform"]["instagram"]["cpl"] == 40
        assert rows["51003"]["byPlatform"]["facebook"]["cpl"] is None  # website ad: no lead-form leads
        assert owner.get(api("/ads/51002")).json()["byPlatform"] == rows["51002"]["byPlatform"]


def test_campaign_shows_the_platform_split_of_its_ads(client, split_ads, connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(AdsStudioDraft(id="ads_00ab", workspace_id=DEV_WORKSPACE, mode="live", status="built", platform="both",
                             campaign_id="rural-banking-access", meta_ids={"campaign_id": "1002"}))
        s.commit()
    detail = client.get(api("/campaigns/rural-banking-access")).json()
    assert detail["adsByPlatform"]["facebook"]["spend"] == 75 and detail["adsByPlatform"]["instagram"]["spend"] == 40
    assert detail["adsByPlatform"]["facebook"]["cpl"] == 75 and detail["adsByPlatform"]["instagram"]["cpl"] is None
    listed = {c["id"]: c for c in client.get(api("/campaigns")).json()}
    assert listed["rural-banking-access"]["adsByPlatform"] == detail["adsByPlatform"]
    assert "adsByPlatform" not in listed["sbi-csp-october"]  # no Meta ads: key absent (contract unchanged)


def test_facebook_page_source_is_optional(db_session, monkeypatch):
    bind_workspace(db_session, DEV_WORKSPACE)
    monkeypatch.setitem(sys.modules, "app.models.facebook", None)
    assert unified._facebook_page(db_session) is None
    summary = unified.dashboard_summary(db_session, platform="facebook")
    assert summary.sources.facebook_page is False and summary.kpis.followers is None


def test_facebook_page_numbers_come_from_part_b_tables(client, connection, db_url):
    fb = pytest.importorskip("app.models.facebook")
    if not inspect(connection).has_table("facebook_page_daily"):
        pytest.skip("Part B tables are not migrated")
    today = datetime.now(timezone.utc).date()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(fb.FacebookPage(id="fbp_00dash01", workspace_id=DEV_WORKSPACE, page_id="777", name="Eko test Page", followers_count=5000,
                              status="connected", connected_at=datetime.now(timezone.utc)))
        s.add(fb.FacebookPage(id="fbp_00dash02", workspace_id=DEV_WORKSPACE, page_id="778", name="Old Page", followers_count=999,
                              status="disconnected", connected_at=datetime.now(timezone.utc)))
        s.flush()
        for i, (reach, impressions, engagements) in enumerate(((1000, 1500, 50), (3000, 4500, 150))):
            s.add(fb.FacebookPageDaily(workspace_id=DEV_WORKSPACE, page_id="fbp_00dash01", date=today - timedelta(days=i), reach=reach,
                                       impressions=impressions, engagements=engagements, captured_at=datetime.now(timezone.utc)))
        s.add(fb.FacebookPageDaily(workspace_id=DEV_WORKSPACE, page_id="fbp_00dash01", date=today - timedelta(days=60), reach=99999,
                                   impressions=99999, engagements=99999, captured_at=datetime.now(timezone.utc)))
        s.commit()
    body = client.get(api("/dashboard/summary?platform=facebook")).json()
    assert body["sources"]["facebookPage"] is True and body["sources"]["facebookAds"] is False
    k = body["kpis"]
    assert (k["followers"], k["reach"], k["impressions"], k["engagementRate"]) == (5000, 4000, 6000, 5.0)
    assert k["adSpendInr"] is None and k["leads"] is None  # no ads synced: null, not 0


def test_seeded_campaign_invariants(db_session):
    bind_workspace(db_session, DEV_WORKSPACE)
    for c in db_session.scalars(select(Campaign)):
        assert c.platform in ("facebook", "instagram", "both")
        assert (c.account_id is None) == (c.platform == "facebook")
