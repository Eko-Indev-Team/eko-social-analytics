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
