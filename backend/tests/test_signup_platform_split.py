"""Kiosk website sign-ups split into Facebook vs Instagram (services/ads/platform_split.signup_platform) and shown wherever
the ad-spend split is: GET /ads/summary, /ads, /ads/{id}, a campaign's adsByPlatform and /dashboard/summary.
Synthetic data only; no network, no real applicants."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import AdsStudioDraft, AdsWebsiteSignup
from app.services import lead_attribution as la
from app.services.ads import platform_split as ps
from app.services.ads import records
from app.services.ads import signups as su

from .conftest import DEV_WORKSPACE, api
from .test_unified_platform import split_ads  # noqa: F401 — imported fixture


# ============================================================================================ the pure rule
@pytest.mark.parametrize("placement,platform", [
    ("Facebook_Mobile_Feed", "facebook"), ("Facebook_Desktop_Feed", "facebook"), ("Facebook_Right_Column", "facebook"),
    ("facebook_feed", "facebook"), ("FACEBOOK_STORIES", "facebook"), ("Messenger_Home", "facebook"), ("messenger_inbox", "facebook"),
    ("Audience_Network_Classic", "facebook"), ("an_classic", "facebook"), ("audience network", "facebook"),
    ("Instagram_Feed", "instagram"), ("Instagram_Stories", "instagram"), ("instagram_reels", "instagram"), ("INSTAGRAM_EXPLORE", "instagram"),
    ("Threads_Feed", "instagram"), ("threads", "instagram"),
])
def test_placement_names_the_platform(placement, platform):
    assert ps.signup_platform(placement=placement) == platform
    # The placement wins over a hand-typed utm_source (our Kiosk link types utm_source=fb on every ad).
    assert ps.signup_platform(placement=placement, utm_source="fb") == platform


@pytest.mark.parametrize("site,platform", [("fb", "facebook"), ("FB", "facebook"), ("msg", "facebook"), ("an", "facebook"),
                                           ("ig", "instagram"), ("IG", "instagram"), ("th", "instagram")])
def test_site_source_name_names_the_platform(site, platform):
    assert ps.signup_platform(site_source_name=site) == platform


@pytest.mark.parametrize("source", ["ig", "IG", "instagram", "Instagram", "ig+instagram_stories", "ig instagram_feed"])
def test_utm_source_instagram(source):
    assert ps.signup_platform(utm_source=source) == "instagram"


@pytest.mark.parametrize("kwargs", [
    {}, {"utm_source": "fb"}, {"utm_source": "facebook"}, {"utm_source": "googleads"}, {"placement": ""}, {"placement": "{{placement}}"},
    {"placement": "unknown_slot"}, {"site_source_name": "xx"}, {"placement": None, "site_source_name": None, "utm_source": None},
])
def test_not_known(kwargs):
    assert ps.signup_platform(**kwargs) is None


@pytest.mark.parametrize("term,platform", [("ig", "instagram"), ("IG", "instagram"), ("th", "instagram"), ("fb", "facebook"),
                                           ("msg", "facebook"), ("an", "facebook"), (" Fb ", "facebook")])
def test_utm_term_site_source_name_comes_first(term, platform):
    # The Kiosk link: utm_source=fb (typed) & utm_term={{site_source_name}}; utm_term wins over placement too.
    assert ps.signup_platform(utm_term=term, utm_source="fb") == platform
    other = "Facebook_Mobile_Feed" if platform == "instagram" else "Instagram_Stories"
    assert ps.signup_platform(utm_term=term, placement=other) == platform


@pytest.mark.parametrize("term", ["", "{{site_source_name}}", "Gujarat 25-45", "csp", "instagram reels"])
def test_other_utm_terms_are_ignored(term):
    assert ps.signup_platform(utm_term=term, utm_source="fb") is None
    assert ps.signup_platform(utm_term=term, placement="Instagram_Feed") == "instagram"  # placement is the fallback


def test_placement_then_site_source_name():
    assert ps.signup_platform(placement="Instagram_Stories", site_source_name="fb") == "instagram"
    assert ps.signup_platform(placement="", site_source_name="ig", utm_source="fb") == "instagram"


def test_kiosk_link_utm_term_is_stored_and_read():
    """The ad link https://kiosk.eko.in/?bank=esaf&utm_source=fb&utm_medium=paid&utm_campaign={{campaign.id}}
    &utm_content={{ad.id}}&utm_term={{site_source_name}} as the Kiosk admin API returns it after Meta filled the macros."""
    app = {"id": 9, "utm_source": "fb", "utm_medium": "paid", "utm_campaign": "1002", "utm_content": "51002", "utm_term": "ig"}
    out = su.to_signup(app)
    assert out["attribution_tier"] == "campaign_matched" and out["utm_term"] == "ig"
    # What the signup sync stores in the row's ``extra`` (services/ads/sync.py: every key that is not a column).
    extra = {k: v for k, v in out.items() if k not in records.SIGNUP_FIELDS and k != "id"}
    ref = ps.signup_ref(utm_source=out["utm_source"], utm_campaign=out["utm_campaign"], matched_campaign_id=out["matched_campaign_id"],
                        attribution_tier=out["attribution_tier"], extra=extra)
    assert ref == ps.SignupRef(ad_id="51002", campaign_id="1002", platform="instagram")


def test_signup_ref_keeps_meta_signups_only():
    ref = ps.signup_ref(utm_source="fb", utm_campaign="1002", matched_campaign_id=None, attribution_tier="campaign_matched",
                        extra={"utm_content": "51002", "placement": "Instagram_Reels"})
    assert ref == ps.SignupRef(ad_id="51002", campaign_id="1002", platform="instagram")
    # Unfilled macros are not ids; a Meta sign-up without placement is "not known".
    ref = ps.signup_ref(utm_source="fb", utm_campaign="{{campaign.id}}", matched_campaign_id=None, attribution_tier="fbclid_only",
                        extra={"utm_content": "{{ad.id}}"})
    assert ref == ps.SignupRef(ad_id=None, campaign_id=None, platform=None)
    assert ps.signup_ref(utm_source="googleads", utm_campaign="", matched_campaign_id=None, attribution_tier="none", extra={}) is None


def test_signup_counts_and_split():
    refs = [ps.SignupRef("a1", "c1", "facebook"), ps.SignupRef("a1", "c1", "instagram"), ps.SignupRef(None, "c1", None),
            ps.SignupRef("a2", "c2", "instagram")]
    assert ps.signup_counts(refs) == {"facebook": 1, "instagram": 2, "unknown": 1}
    assert ps.signup_counts(refs, ad_ids=["a1"]) == {"facebook": 1, "instagram": 1, "unknown": 0}
    assert ps.signup_counts(refs, ad_ids=["a1"], campaign_ids=["c1"]) == {"facebook": 1, "instagram": 1, "unknown": 1}
    out = ps.split([("a1", {"platform": [{"publisher_platform": "facebook", "spend": "90"}, {"publisher_platform": "instagram", "spend": "30"}]})],
                   {}, {"facebook": 3, "instagram": 0, "unknown": 2})
    assert out["facebook"]["website_signups"] == 3 and out["facebook"]["cost_per_signup"] == 30
    assert out["instagram"]["website_signups"] == 0 and out["instagram"]["cost_per_signup"] is None
    assert out["signups_platform_unknown"] == 2
    assert "website_signups" not in ps.split([], {})["facebook"]  # callers that pass no sign-ups get the old shape


def test_form_keeps_site_source_name_and_leads_page_reads_the_placement():
    out = su.to_signup({"id": 7, "utm_source": "fb", "placement": "Instagram_Stories", "site_source_name": "ig"})
    assert out["placement"] == "Instagram_Stories" and out["site_source_name"] == "ig"
    a = la.for_signup(utm_source="fb", utm_medium="paid", utm_campaign="1002", attribution_tier="campaign_matched",
                      extra={"placement": "Instagram_Stories"})
    assert (a.certainty, a.placement, a.tab, a.platform) == ("exact", "instagram", "instagram", "instagram")
    # The Leads page agrees with the split: utm_term={{site_source_name}} first.
    a = la.for_signup(utm_source="fb", utm_medium="paid", utm_campaign="1002", attribution_tier="campaign_matched",
                      extra={"utm_term": "ig", "placement": "Facebook_Mobile_Feed"})
    assert (a.certainty, a.placement, a.platform) == ("exact", "instagram", "instagram") and "utm_term=ig" in a.evidence
    assert la.placement_of("Messenger_Home") == "messenger" and la.placement_of("{{placement}}") is None


# ============================================================================================ API
@pytest.fixture
def placed_signups(connection):
    # sid, utm_source, utm_campaign, tier, extra
    rows = [("701", "fb", "1002", "campaign_matched", {"utm_content": "51002", "placement": "Instagram_Stories"}),
            ("702", "fb", "1002", "campaign_matched", {"utm_content": "51002", "placement": "Facebook_Mobile_Feed"}),
            ("703", "fb", "1003", "campaign_matched", {"utm_content": "51003", "placement": "facebook_feed"}),
            ("704", "fb", "1002", "campaign_matched", {}),  # an older link: no utm_term / placement
            ("706", "fb", "1003", "campaign_matched", {"utm_content": "51003", "utm_term": "ig"}),  # the current link
            ("705", "googleads", "", "none", {})]  # not a Meta ad: in no split
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        for sid, src, campaign, tier, extra in rows:
            s.add(AdsWebsiteSignup(workspace_id=DEV_WORKSPACE, signup_id=sid, submitted_at="2026-12-20T10:00:00+05:30", utm_source=src,
                                   utm_medium="paid", utm_campaign=campaign, attribution_tier=tier, extra=extra))
        s.commit()


def test_ads_summary_and_rows_split_signups(client, split_ads, placed_signups):  # noqa: F811
    summary = client.get(api("/ads/summary")).json()["byPlatform"]
    # Facebook spend 225 (Facebook + Messenger + Audience Network rows of 3 ads), Instagram 120.
    assert (summary["facebook"]["websiteSignups"], summary["facebook"]["costPerSignup"]) == (2, 112.5)
    assert (summary["instagram"]["websiteSignups"], summary["instagram"]["costPerSignup"]) == (2, 60)
    assert summary["signupsPlatformUnknown"] == 1
    rows = {r["id"]: r["byPlatform"] for r in client.get(api("/ads")).json()}
    assert (rows["51002"]["facebook"]["websiteSignups"], rows["51002"]["facebook"]["costPerSignup"]) == (1, 75)
    assert (rows["51002"]["instagram"]["websiteSignups"], rows["51002"]["instagram"]["costPerSignup"]) == (1, 40)
    assert rows["51002"]["signupsPlatformUnknown"] == 0  # 704 names a campaign, not this ad
    assert rows["51001"]["facebook"]["websiteSignups"] == 0 and rows["51001"]["facebook"]["costPerSignup"] is None
    assert rows["51003"]["facebook"]["websiteSignups"] == 1 and rows["51003"]["instagram"]["websiteSignups"] == 1  # 703, 706
    assert client.get(api("/ads/51002")).json()["byPlatform"] == rows["51002"]


def test_campaign_and_dashboard_split_signups(client, split_ads, placed_signups, connection):  # noqa: F811
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(AdsStudioDraft(id="ads_00sg", workspace_id=DEV_WORKSPACE, mode="live", status="built", platform="both",
                             campaign_id="rural-banking-access", meta_ids={"campaign_id": "1002"}))
        s.commit()
    split = client.get(api("/campaigns/rural-banking-access")).json()["adsByPlatform"]
    assert (split["facebook"]["websiteSignups"], split["facebook"]["costPerSignup"]) == (1, 75)
    assert (split["instagram"]["websiteSignups"], split["instagram"]["costPerSignup"]) == (1, 40)
    assert split["signupsPlatformUnknown"] == 1  # 704: campaign 1002, no placement

    body = client.get(api("/dashboard/summary")).json()
    fb, ig, total = body["byPlatform"]["facebook"], body["byPlatform"]["instagram"], body["kpis"]
    assert (fb["websiteSignups"], fb["costPerSignupInr"]) == (2, 112.5)
    assert (ig["websiteSignups"], ig["costPerSignupInr"]) == (2, 60)
    assert (total["websiteSignups"], total["costPerSignupInr"]) == (5, 60)  # all 5 Meta-ad sign-ups, 300 INR
    assert body["signupsPlatformUnknown"] == 1


def test_no_ads_means_no_signup_numbers(empty_client):
    body = empty_client.get(api("/dashboard/summary")).json()
    assert body["signupsPlatformUnknown"] is None and body["kpis"]["websiteSignups"] is None


def test_signup_sync_persists_utm_term_and_the_split_reads_it(connection, db_url):
    """run_signup_sync with a fake fetcher (no network): the form's utm_term is stored in the row's extra and read back."""
    from app.services.ads import sync

    from .test_ads_core_sync import ads_settings

    def fetch(settings, known):
        return [su.to_signup({"id": 801, "utm_source": "fb", "utm_medium": "paid", "utm_campaign": "1002", "utm_content": "51002",
                              "utm_term": "ig", "submitted_at": "2026-12-27T10:00:00+05:30"}, known)]

    with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
        bind_workspace(db, DEV_WORKSPACE)
        assert sync.run_signup_sync(db, ads_settings(db_url), signup_fetcher=fetch)["newSignups"] == 1
        row = db.query(AdsWebsiteSignup).filter_by(signup_id="801").one()
        assert row.extra["utm_term"] == "ig" and row.extra["utm_content"] == "51002"
        assert ps.SignupRef(ad_id="51002", campaign_id="1002", platform="instagram") in ps.load_signups(db)
