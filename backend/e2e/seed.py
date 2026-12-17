"""Deterministic synthetic fixtures for the browser E2E suite.

Applied once per run to a database that has just been upgraded through the real Alembic chain; the result becomes the
run's template database, and every test starts from a fresh copy of it (``/__control/reset``). Nothing here invents
live metrics: live workspaces get people, a few synthetic leads, reference datasets Ad Studio needs and in-app
notifications written through the real ``notify()`` service. Connections, drafts and provider operations are created
by the tests themselves through the real API and the mock provider.

Workspaces
* ``ws-e2e-alpha`` "Alpha Synthetic Co" (live): Owner, Admin, Editor, Viewer.
* ``ws-e2e-beta``  "Beta Synthetic Co"  (live): Owner.
* ``ws-eko-india`` the repository's demonstration dataset (``is_demo``), plus a synthetic Owner account.

All addresses use the reserved ``.example`` domain. The password is a per-repository synthetic constant (not a secret).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.tenancy import bind_workspace
from app.models import AdsLead, AdsMetaAd, AdsReferenceDataset, TeamMember, User
from app.seed.loader import seed_demo_data
from app.services.auth import create_workspace, hash_password
from app.services.common import utcnow
from app.services.notifications import Event, notify

ALPHA, BETA, DEMO = "ws-e2e-alpha", "ws-e2e-beta", "ws-eko-india"


@dataclass(frozen=True)
class Person:
    key: str
    workspace: str
    name: str
    email: str
    access: str


PEOPLE = (
    Person("alpha-owner", ALPHA, "Olivia Owner", "owner@alpha.e2e.example", "Owner"),
    Person("alpha-admin", ALPHA, "Adam Admin", "admin@alpha.e2e.example", "Admin"),
    Person("alpha-editor", ALPHA, "Edith Editor", "editor@alpha.e2e.example", "Editor"),
    Person("alpha-viewer", ALPHA, "Victor Viewer", "viewer@alpha.e2e.example", "Viewer"),
    Person("beta-owner", BETA, "Bea Owner", "owner@beta.e2e.example", "Owner"),
    Person("demo-owner", DEMO, "Dara Demo", "demo@demo.e2e.example", "Owner"),
)

# Minimal Ad Studio reference data (synthetic districts / villages; same shapes as tests/test_ads_studio_rules.py).
DATASETS = {
    "csp_geocoded": [
        {"ao": "x", "district": "TESTPUR", "tehsil": "T1", "village": "Alpha", "tv_code": None, "flag": "",
         "geo": {"lat": 26.1, "lon": 80.1, "matched_level": "village"}},
        {"ao": "x", "district": "KHERI", "tehsil": "K", "village": "Gamma", "tv_code": None, "flag": "",
         "geo": {"lat": 27.0, "lon": 80.5, "matched_level": "district"}},
    ],
    "punjab_haryana_tehsils_geocoded": [
        {"district": "SAMPLEGARH", "tehsil": "S1", "state": "Haryana", "geo": {"lat": 29.5, "lon": 76.9, "matched_level": "tehsil"}},
    ],
    "csp_villages_geocoded": [
        {"ao": "x", "district": "VILLAGEDIST", "tehsil": "V1", "village_raw": "Eta (HQ)", "tv_code": "V-001", "flag_remarks": "",
         "village_clean": "Eta", "state": "Punjab", "pincode": "140001", "match_level": "village"},
    ],
}

LEADS = {
    ALPHA: [
        ("910000000000001", "Asha Synthetic", "+91 90000 00001", "sbi_strong", "140001"),
        ("910000000000002", "Ravi Synthetic", "+91 90000 00002", "esaf_pitch", "140002"),
        ("910000000000003", "Meera Synthetic", "+91 90000 00003", "not_qualified", "110001"),
    ],
    BETA: [("920000000000001", "Bharat BetaOnly", "+91 90000 00009", "sbi_strong", "140001")],
}
# One synced synthetic ad per live workspace (what a Meta Ads sync stores), so its lead-form leads are listed.
ADS = {ALPHA: ("930000000000001", "930000000000101", "Alpha synthetic lead campaign"),
       BETA: ("940000000000001", "940000000000101", "Beta synthetic lead campaign")}


def seed(db: Session, password: str) -> dict:
    """``password`` is generated per run by the launcher; every seeded person signs in with it."""
    seed_demo_data(db)  # the repository's demonstration workspace, unchanged
    for wid, name in ((ALPHA, "Alpha Synthetic Co"), (BETA, "Beta Synthetic Co")):
        create_workspace(db, workspace_id=wid, name=name, created_by="E2E seed")
    hashed = hash_password(password)
    for position, p in enumerate(PEOPLE):
        bind_workspace(db, p.workspace)
        user = User(id=f"usr_e2e_{p.key}", email=p.email, name=p.name, password_hash=hashed, password_changed_at=utcnow())
        db.add(user)
        db.flush()
        db.add(TeamMember(id=f"mem-e2e-{p.key}", workspace_id=p.workspace, user_id=user.id, name=p.name, email=p.email,
                          role=p.access, access=p.access, status="active", last_active_label="Never", position=100 + position,
                          is_demo=False))
        db.flush()
    for wid, rows in LEADS.items():
        bind_workspace(db, wid)
        ad_id, campaign_id, campaign_name = ADS[wid]
        db.add(AdsMetaAd(workspace_id=wid, ad_id=ad_id, account_id="act_4242", account_name="Synthetic ad account", campaign_id=campaign_id,
                         campaign_name=campaign_name, status="PAUSED", objective="OUTCOME_LEADS", channel="lead_form",
                         ad_name=f"{campaign_name} ad", created_time="2026-11-20T09:00:00+0000",
                         last_seen_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC)))
        for meta_id, name, phone, status, pincode in rows:
            db.add(AdsLead(workspace_id=wid, meta_lead_id=meta_id, ad_id=ad_id, form_id="e2e-form-1", created_time="2026-12-01T10:00:00+0000",
                           answers={"full_name": name}, name=name, phone=phone, submitted_pincode=pincode,
                           qualification_status=status, qualified=status in ("sbi_strong", "esaf_strong"), platform="facebook"))
        db.flush()
    bind_workspace(db, ALPHA)
    for dataset, rows in DATASETS.items():
        db.add(AdsReferenceDataset(workspace_id=ALPHA, name=dataset, source_file=f"{dataset}.json", row_count=len(rows), data=rows))
    db.flush()
    _notifications(db)
    return {"workspaces": [ALPHA, BETA, DEMO], "people": len(PEOPLE)}


# Unit 9 (P1-17 / P1-18 / X-3) journeys load this on demand (POST /__control/seed/unit9-leads), so the base seed and the
# other journeys' counts stay as they are. All synthetic: invented names, reserved-looking numbers, no real person.
UNIT9_AD_LEADS = 27  # + the 3 seeded Alpha ad leads = 30, i.e. two pages at 25 per page
UNIT9_IG = (("comment", "Kiran Comment"), ("comment", "Lata Comment"), ("comment", "Mohan Comment"), ("dm", "Nisha Dm"),
            ("bio_link", "Om Website"))


def seed_unit9(db: Session) -> dict:
    from app.models import Campaign, Lead
    from app.services.ads import attribution

    bind_workspace(db, ALPHA)
    ad_id, _campaign_id, _name = ADS[ALPHA]
    for n in range(UNIT9_AD_LEADS):
        db.add(AdsLead(workspace_id=ALPHA, meta_lead_id=f"9100000000001{n:02d}", ad_id=ad_id, form_id="e2e-form-1",
                       created_time=f"2026-11-{1 + n:02d}T09:00:00+0000", answers={}, name=f"Pager Synthetic {n:02d}",
                       phone=f"+91 90000 10{n:03d}", qualification_status="needs_info", platform="instagram" if n % 3 == 0 else "facebook",
                       education_ok=(None, True, False)[n % 3]))
    db.add(Campaign(id="cmp-e2e-alpha-ig", workspace_id=ALPHA, code="E2E-IG", name="Alpha organic", objective="Lead Generation",
                    focus="Synthetic", status="active", owner="Olivia Owner", target_regions=[], hashtags=[], is_demo=False))
    db.flush()
    for n, (source, name) in enumerate(UNIT9_IG):
        db.add(Lead(id=f"lead-e2e-u9-{n}", workspace_id=ALPHA, campaign_id="cmp-e2e-alpha-ig", name=name, handle=f"e2e_u9_{n}",
                    location="Testpur", score=50, status="new", source=source, last_contact_label="1d ago", first_message="Interested",
                    is_demo=False))
    db.flush()
    backfilled = attribution.backfill(db)  # what the migration does: the stored ad's campaign, marked as ad-derived
    lead = db.scalar(select(AdsLead).where(AdsLead.workspace_id == ALPHA, AdsLead.meta_lead_id == "910000000000001"))
    attribution.apply(lead, lead_campaign_id="930000000000101", lead_adset_id="930000000000201")  # as if Meta's lead record said so
    db.flush()
    return {"adLeads": UNIT9_AD_LEADS + len(LEADS[ALPHA]), "instagramLeads": len(UNIT9_IG), "backfilled": backfilled}


# Unit 10 (P1-2 slices A + B) journeys load this on demand (POST /__control/seed/unit10-synced): what the Instagram and
# Facebook syncs would have stored for Alpha (one account, one Page), plus one Beta row that must never reach Alpha.
# All synthetic. Instagram media 0..25 are images (+ 1 reel + 3 Facebook posts = 30 items: two pages at 24 per page).
UNIT10_IG_MEDIA = 26
UNIT10_SYNC = datetime(2026, 12, 16, 6, 0, tzinfo=UTC)


def seed_unit10(db: Session) -> dict:
    from datetime import timedelta

    from app.models import FacebookComment, FacebookPage, FacebookPost, InstagramComment, InstagramConnection, InstagramMedia, InstagramMediaInsight
    from app.models.enums import IgConnectionStatus

    def connection(wid: str, cid: str, username: str) -> None:
        db.add(InstagramConnection(id=cid, workspace_id=wid, ig_user_id=f"17841{cid[-6:]}", username=username, status=IgConnectionStatus.connected,
                                   granted_scopes=[], connected_at=UNIT10_SYNC - timedelta(days=20), last_synced_at=UNIT10_SYNC))
        db.flush()

    def media(wid: str, cid: str, mid: str, n: int, caption: str, **kw) -> None:
        db.add(InstagramMedia(id=mid, workspace_id=wid, connection_id=cid, ig_media_id=f"18{n:015d}", media_type=kw.get("media_type", "IMAGE"),
                              media_product_type=kw.get("product", "FEED"), caption=caption, permalink=f"https://www.instagram.com/p/e2e{n}/",
                              posted_at=datetime(2026, 11, 1, 9, 0, tzinfo=UTC) + timedelta(days=n), like_count=kw.get("likes"),
                              comments_count=kw.get("comments"), first_seen_at=UNIT10_SYNC, last_seen_at=UNIT10_SYNC))
        db.flush()

    bind_workspace(db, ALPHA)
    connection(ALPHA, "igc_e2e_alpha1", "alpha_synthetic")
    for n in range(UNIT10_IG_MEDIA):
        media(ALPHA, "igc_e2e_alpha1", f"igm_e2e_{n:02d}", n, f"Alpha synthetic post {n:02d}", likes=10 + n, comments=n % 4)
    media(ALPHA, "igc_e2e_alpha1", "igm_e2e_reel", 40, "Alpha synthetic reel", media_type="VIDEO", product="REELS", likes=500, comments=None)
    for metric, value in (("views", 4200), ("reach", None), ("shares", 0), ("saved", 31), ("total_interactions", 560)):
        db.add(InstagramMediaInsight(workspace_id=ALPHA, media_id="igm_e2e_reel", metric=metric, period="lifetime", value=value,
                                     status="ok" if value is not None else "unavailable", captured_at=UNIT10_SYNC, api_version="v26.0"))
    for metric, value in (("views", 3000), ("reach", 2500)):
        db.add(InstagramMediaInsight(workspace_id=ALPHA, media_id="igm_e2e_reel", metric=metric, period="lifetime", value=value,
                                     status="ok", captured_at=UNIT10_SYNC - timedelta(days=2), api_version="v26.0"))
    db.add(FacebookPage(id="fbp_e2e_alpha", workspace_id=ALPHA, page_id="610000000000001", name="Alpha Synthetic Page", status="connected",
                        connected_at=UNIT10_SYNC - timedelta(days=20), last_synced_at=UNIT10_SYNC + timedelta(hours=1)))
    db.flush()
    for n, (message, likes, reach) in enumerate((("Alpha page camp notice", 40, 900), ("Alpha page old post", 3, None), ("Alpha page update", 12, 300))):
        db.add(FacebookPost(id=f"fbpo_e2e_{n}", workspace_id=ALPHA, page_id="fbp_e2e_alpha", fb_post_id=f"610000000000001_{n}", message=message,
                            permalink=f"https://www.facebook.com/e2e/{n}", created_time=datetime(2026, 11, 10 + n, 12, 0, tzinfo=UTC), type="added_photos",
                            likes=likes, comments=1, shares=None, reach=reach, impressions=reach and reach * 2, status="published",
                            last_synced_at=UNIT10_SYNC + timedelta(hours=1)))
    db.flush()
    for n, (text_, user, parent, hidden, likes) in enumerate((("How do I apply for the CSP?", "kiran_synthetic", None, False, 2),
                                                             ("Please DM us", "alpha_synthetic", "m-parent-0", False, None),
                                                             ("Spam synthetic link", "spam_synthetic", None, True, None))):
        db.add(InstagramComment(id=f"igcm_e2e_{n}", workspace_id=ALPHA, connection_id="igc_e2e_alpha1", media_id="igm_e2e_reel",
                                ig_comment_id=f"m-{n}", parent_ig_comment_id=parent, text=text_, username=user, like_count=likes, hidden=hidden,
                                commented_at=datetime(2026, 12, 12, 8 + n, 0, tzinfo=UTC), first_seen_at=UNIT10_SYNC, last_seen_at=UNIT10_SYNC))
    db.add(FacebookComment(id="fbcm_e2e_0", workspace_id=ALPHA, page_id="fbp_e2e_alpha", post_id="fbpo_e2e_0", fb_comment_id="fbm-0",
                           author_name="Lata Synthetic", from_page=False, message="Where is the camp?", created_time=datetime(2026, 12, 12, 7, 0, tzinfo=UTC),
                           like_count=4, is_hidden=False))
    db.flush()

    bind_workspace(db, BETA)
    connection(BETA, "igc_e2e_beta01", "beta_synthetic")
    media(BETA, "igc_e2e_beta01", "igm_e2e_beta", 50, "Beta-only synthetic post", likes=999, comments=1)
    db.add(InstagramComment(id="igcm_e2e_beta", workspace_id=BETA, connection_id="igc_e2e_beta01", media_id="igm_e2e_beta", ig_comment_id="m-beta",
                            text="Beta-only synthetic comment", username="beta_person", commented_at=datetime(2026, 12, 13, 8, 0, tzinfo=UTC),
                            first_seen_at=UNIT10_SYNC, last_seen_at=UNIT10_SYNC))
    db.flush()
    return {"alphaContent": UNIT10_IG_MEDIA + 1 + 3, "alphaComments": 4, "betaContent": 1}


def _notifications(db: Session) -> None:
    """In-app notifications through the real service (preferences, sanitising, per-recipient rows); e-mail is off."""
    bind_workspace(db, ALPHA)
    notify(db, Event(event_type="sync.failed", key="e2e-alpha-sync-failed", category="account", title="Alpha synthetic sync failed",
                     body="The synthetic Page could not be read. Nothing was changed.", severity="high", href="/accounts"),
           permission="accounts:manage", email=False)
    notify(db, Event(event_type="lead.received", key="e2e-alpha-lead", category="leads", title="Alpha synthetic lead received",
                     body="A synthetic lead arrived from a test form.", href="/leads"), permission="read", email=False)
    bind_workspace(db, BETA)
    notify(db, Event(event_type="lead.received", key="e2e-beta-lead", category="leads", title="Beta-only synthetic notification",
                     body="Visible only in Beta Synthetic Co.", href="/leads"), permission="read", email=False)
    db.flush()


# Unit 11 (METRICS-1 Wave 1) journeys load this on demand (POST /__control/seed/unit11-dashboard): what the Instagram,
# Facebook Page and Meta Ads syncs would have stored for Alpha, dated relative to today (the dashboard's period is the
# last complete days in the workspace timezone), plus one Beta ad that must never reach Alpha. All synthetic.
def seed_unit11(db: Session) -> dict:
    from datetime import timedelta

    from app.models import FacebookPage, FacebookPageDaily, InstagramAccountInsight, InstagramConnection, InstagramMedia, InstagramMediaInsight
    from app.models.enums import IgConnectionStatus

    now = utcnow()
    synced = now - timedelta(hours=1)
    today = (now + timedelta(hours=5, minutes=30)).date()  # Alpha's timezone is Asia/Kolkata

    bind_workspace(db, ALPHA)
    db.add(InstagramConnection(id="igc_e2e_u11", workspace_id=ALPHA, ig_user_id="17841000000111", username="alpha_dash", status=IgConnectionStatus.connected,
                               granted_scopes=[], connected_at=now - timedelta(days=60), last_synced_at=synced, followers_count=1200))
    db.flush()
    for metric, value in (("reach", 5000), ("views", 9000), ("total_interactions", 200)):
        db.add(InstagramAccountInsight(workspace_id=ALPHA, connection_id="igc_e2e_u11", metric=metric, metric_type="total_value", period="day",
                                       range_start=synced - timedelta(days=28), range_end=synced, value=value, status="ok", captured_at=synced,
                                       api_version="v26.0"))
    for back, value in ((2, 310), (3, None), (4, 280)):
        start = datetime.combine(today - timedelta(days=back), datetime.min.time(), tzinfo=UTC) - timedelta(hours=5, minutes=30)
        db.add(InstagramAccountInsight(workspace_id=ALPHA, connection_id="igc_e2e_u11", metric="reach", metric_type="time_series", period="day",
                                       range_start=start, range_end=start + timedelta(days=1), value=value,
                                       status="ok" if value is not None else "unavailable", captured_at=synced, api_version="v26.0"))
    db.add(InstagramMedia(id="igm_e2e_u11_top", workspace_id=ALPHA, connection_id="igc_e2e_u11", ig_media_id="18000000000001100", media_type="IMAGE",
                          media_product_type="FEED", caption="Alpha dashboard top post", posted_at=now - timedelta(days=5), like_count=50, comments_count=4,
                          first_seen_at=synced, last_seen_at=synced))
    db.flush()
    db.add(InstagramMediaInsight(workspace_id=ALPHA, media_id="igm_e2e_u11_top", metric="reach", period="lifetime", value=1800, status="ok",
                                 captured_at=synced, api_version="v26.0"))
    db.add(FacebookPage(id="fbp_e2e_u11", workspace_id=ALPHA, page_id="610000000001100", name="Alpha Dashboard Page", status="connected",
                        connected_at=now - timedelta(days=60), last_synced_at=synced))
    db.flush()
    for back in range(1, 21):  # 20 of the 28 days synced: Facebook sums are partial
        db.add(FacebookPageDaily(workspace_id=ALPHA, page_id="fbp_e2e_u11", date=today - timedelta(days=back), followers=3000 + back, new_followers=2,
                                 reach=100, impressions=50, engagements=5, captured_at=synced))

    def ad(wid: str, ad_id: str, spend: float, impressions: int, clicks: int, currency: str | None, *, lead_form: str | None = None,
           status: str = "ok") -> None:
        metrics = {"impressions": impressions, "reach": impressions // 2, "clicks": clicks, "ctr": 0, "cpc": 0, "cpm": 0, "spend": spend, "link_clicks": 0,
                   "landing_page_views": 0, "leads": 0, "insights_status": status}
        if currency:
            metrics["account_currency"] = currency
        db.add(AdsMetaAd(workspace_id=wid, ad_id=ad_id, account_id=f"act_{ad_id[-4:]}", account_name="Synthetic account", campaign_id=f"{ad_id}9",
                         campaign_name="Synthetic Unit 11 campaign", ad_name=f"Unit 11 ad {ad_id[-4:]}", status="ACTIVE", metrics=metrics,
                         lead_form_id=lead_form, last_seen_at=synced))
        db.flush()

    ad(ALPHA, "930000000011001", 1000, 10000, 100, "INR", lead_form="e2e-form-u11")
    ad(ALPHA, "930000000011002", 400, 4000, 40, "INR")
    ad(ALPHA, "930000000011003", 0, 0, 0, "INR", status="failed")
    ad(ALPHA, "930000000011004", 50, 5000, 25, "USD")
    created = (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S+0000")
    for n, phone in enumerate(("+91 98000 11001", "098000-11001", "+91 98000 11002")):  # the first two are one person
        db.add(AdsLead(workspace_id=ALPHA, meta_lead_id=f"9110000000011{n:02d}", ad_id="930000000011001", form_id="e2e-form-u11", created_time=created,
                       answers={}, name=f"Dash Synthetic {n}", phone=phone, platform="facebook", qualification_status="needs_info"))
    db.flush()

    bind_workspace(db, BETA)
    ad(BETA, "940000000011001", 999999, 1, 1, "INR")
    return {"alphaAds": 4, "alphaAdLeads": 3, "betaAds": 1}
