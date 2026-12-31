"""Facebook vs Instagram attribution of leads (services/lead_attribution.py) and the reconciled tab counts on
GET /leads/unified. Synthetic data only; no network, no real applicants."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import AdsWebsiteSignup
from app.services import lead_attribution as la
from app.services.ads import platform_split, signups as su

from .conftest import DEV_WORKSPACE, api


def sig(source="", medium="", campaign="", tier="none", matched=None, **extra):
    return la.for_signup(utm_source=source, utm_medium=medium, utm_campaign=campaign, attribution_tier=tier,
                         matched_campaign_name=matched, extra=extra)


# ============================================================================================ rules
@pytest.mark.parametrize("source,placement,tab", [
    ("fb", "facebook", "facebook"), ("ig", "instagram", "instagram"), ("msg", "messenger", "facebook"),
    ("an", "audience_network", "facebook"), ("th", "threads", "instagram"), ("IG", "instagram", "instagram"),
    ("fb+facebook_feed", "facebook", "facebook"), ("ig instagram_stories", "instagram", "instagram"),
])
def test_site_source_name_is_exact(source, placement, tab):
    a = sig(source, "paid_social", "120200000000001", tier="campaign_matched")
    assert (a.certainty, a.placement, a.tab, a.meta_ad) == ("exact", placement, tab, True)
    assert a.platform == (placement if placement in ("facebook", "instagram") else None)


@pytest.mark.parametrize("source,tab", [("facebook", "facebook"), ("Facebook", "facebook"), ("instagram", "instagram")])
def test_typed_platform_is_tagged(source, tab):
    a = sig(source, "paid_social", "esaf_banking_agent")
    assert (a.certainty, a.tab) == ("tagged", tab) and "tagged" in a.chip and a.campaign == "esaf_banking_agent"


@pytest.mark.parametrize("kwargs", [
    {"source": "Bank Sakhi", "medium": "lead_import"},
    {"source": "", "campaign": "bank_sakhi_dec"},
    {"source": "", "tier": "fbclid_only"},
    {"source": "", "has_fbclid": True},
    {"source": "meta"},
])
def test_meta_without_platform_counts_under_facebook(kwargs):
    a = sig(**kwargs)
    assert (a.certainty, a.tab, a.placement, a.platform, a.meta_ad) == ("unrecorded", "facebook", None, None, True)
    assert a.chip == "Meta ad · Facebook or Instagram (not recorded)" and a.evidence


@pytest.mark.parametrize("source,channel", [
    ("googleads", "Google Ads"), ("WhatsApp Campaign", "WhatsApp"), ("chatgpt.com", "ChatGPT"), ("partner-x", "partner-x"),
])
def test_other_sources_are_not_meta(source, channel):
    a = sig(source, "cpc")
    assert (a.certainty, a.tab, a.meta_ad, a.channel) == ("none", None, False, channel)


def test_untagged_visit_and_placeholders():
    a = sig("", "", "<campaign name>")
    assert (a.certainty, a.tab, a.campaign, a.chip) == ("none", None, None, "Direct / untagged link")
    assert sig("ig", campaign="120200000000009", matched="Kiosk Dec").campaign == "Kiosk Dec"
    assert sig("ig", campaign="120200000000009").campaign == "Meta campaign 120200000000009"
    assert sig("fb", utm_content="Reel 3").ad == "Reel 3" and sig("fb", utm_content="{{ad.name}}").ad is None


def test_referrer_is_used_when_nothing_else_says():
    assert sig(referrer="https://l.instagram.com/").tab == "instagram"
    assert sig(referrer="https://lm.facebook.com/").tab == "facebook"


def test_lead_form_and_instagram_leads():
    assert (la.for_lead_form("instagram").certainty, la.for_lead_form("instagram").tab) == ("exact", "instagram")
    unknown = la.for_lead_form(None)
    assert (unknown.certainty, unknown.tab) == ("unrecorded", "facebook")
    ig = la.for_instagram_lead("Instagram comment")
    assert (ig.certainty, ig.tab, ig.meta_ad) == ("organic", "instagram", False)


def test_live_shaped_mix_reconciles():
    """The 367 Kiosk form applicants as they were on 2026-12-24 (aggregates only): 203 from Meta ads, 164 not."""
    mix = ([("bank sakhi", "lead_import", "none")] * 123 + [("", "", "none")] * 118 + [("googleads", "cpc", "none")] * 29
           + [("", "", "fbclid_only")] * 27 + [("an", "paid", "campaign_matched")] * 22 + [("facebook", "paid_social", "none")] * 16
           + [("chatgpt.com", "", "none")] * 11 + [("fb", "paid", "campaign_matched")] * 9 + [("ig", "paid", "campaign_matched")] * 4
           + [("whatsapp campaign", "", "none")] * 5 + [("facebook", "paid_social", "campaign_matched")] * 2 + [("autogmap", "whatsapp", "none")])
    assert len(mix) == 367
    items = [("kiosk", sig(src, med, tier=tier)) for src, med, tier in mix]
    b = la.breakdown(items)
    assert b == {"facebook_exact": 31, "facebook_tagged": 18, "facebook_unrecorded": 150, "facebook_organic": 0, "instagram_exact": 4,
                 "instagram_tagged": 0, "instagram_organic": 0, "kiosk_meta": 203, "kiosk_other": 164}
    facebook = b["facebook_exact"] + b["facebook_tagged"] + b["facebook_unrecorded"] + b["facebook_organic"]
    instagram = b["instagram_exact"] + b["instagram_tagged"] + b["instagram_organic"]
    assert (facebook, instagram) == (199, 4) and facebook + instagram + b["kiosk_other"] == 367


def test_threads_placement_counts_under_instagram_in_the_spend_split():
    totals = platform_split.empty_totals()
    platform_split.add_breakdown(totals, [{"publisher_platform": "threads", "spend": "7", "impressions": "70"},
                                          {"publisher_platform": "messenger", "spend": "3", "impressions": "30"}])
    assert totals["instagram"]["spend"] == 7 and totals["facebook"]["spend"] == 3


def test_signup_keeps_evidence_but_never_the_click_id():
    out = su.to_signup({"id": 1, "utm_source": "ig", "fbclid": "IwAR-secret", "utm_content": "Reel 3", "utm_term": "Gujarat 25-45",
                        "landing_path": "/apply", "placement": ""})
    assert out["has_fbclid"] is True and out["utm_content"] == "Reel 3" and out["landing_path"] == "/apply"
    assert "placement" not in out and "IwAR-secret" not in str(out)


# ============================================================================== API: tabs reconcile
@pytest.fixture
def mixed_signups(connection):
    rows = [("601", "fb", "paid_social", "campaign_matched", {}), ("602", "ig", "paid_social", "campaign_matched", {"utm_content": "Reel 3"}),
            ("603", "Bank Sakhi", "lead_import", "none", {}), ("604", "", "", "fbclid_only", {}), ("605", "googleads", "cpc", "none", {}),
            ("606", "", "", "none", {}), ("607", "facebook", "paid_social", "none", {})]
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        for sid, src, med, tier, extra in rows:
            s.add(AdsWebsiteSignup(workspace_id=DEV_WORKSPACE, signup_id=sid, submitted_at=f"2026-12-{10 + int(sid) - 600}T10:00:00+05:30",
                                   utm_source=src, utm_medium=med, utm_campaign="", attribution_tier=tier, extra=extra))
        s.commit()


def test_unified_tabs_reconcile_with_kiosk_applicants(client, mixed_signups):
    body = client.get(api("/leads/unified?pageSize=200")).json()
    c, b = body["counts"], body["attributionCounts"]
    assert c["kiosk"] == 7 and b["kioskMeta"] == 5 and b["kioskOther"] == 2
    assert c["facebook"] == b["facebookExact"] + b["facebookTagged"] + b["facebookUnrecorded"]
    assert c["instagram"] == b["instagramExact"] + b["instagramTagged"] + b["instagramOrganic"]
    assert c["all"] == c["facebook"] + c["instagram"] + b["kioskOther"] == body["total"]
    assert (b["facebookExact"], b["facebookTagged"], b["facebookUnrecorded"]) == (1, 1, 2)
    fb = client.get(api("/leads/unified?platform=facebook&pageSize=200")).json()
    assert fb["total"] == c["facebook"] and {"kiosk:601", "kiosk:603", "kiosk:604", "kiosk:607"} <= {i["id"] for i in fb["items"]}
    ig = {i["id"]: i for i in client.get(api("/leads/unified?platform=instagram&pageSize=200")).json()["items"]}
    assert ig["kiosk:602"]["platform"] == "instagram" and ig["kiosk:602"]["adName"] == "Reel 3"
    assert ig["kiosk:602"]["attribution"]["chip"] == "Meta ad · Instagram"
    kiosk = {i["id"]: i for i in client.get(api("/leads/unified?platform=kiosk&pageSize=200")).json()["items"]}
    assert kiosk["kiosk:605"]["attribution"]["channel"] == "Google Ads" and kiosk["kiosk:605"]["attribution"]["countedUnder"] is None
    assert kiosk["kiosk:603"]["attribution"]["chip"] == "Meta ad · Facebook or Instagram (not recorded)"
    # Searching by the source chip finds the Bank Sakhi / fbclid leads.
    assert client.get(api("/leads/unified?platform=kiosk&q=not recorded")).json()["total"] == 2
