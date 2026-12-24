"""Chat with NADIA: intents (English, Hinglish, Devanagari), live-data answers, role rules, confirm-before-change,
Claude caps and the host bridge (claim / ingest). Synthetic data only; no network, no Claude."""

from __future__ import annotations

import io
import json
from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.chat import bridge, lang, service
from app.core.tenancy import bind_workspace
from app.models import ActivityEvent, Agent, AdsLead, AdsMetaAd, AdsWebsiteSignup, ChatQuestion
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

PHONE = "9876543210"


# ===================================================================================== pure helpers (no database)
@pytest.mark.parametrize("question, expected", [
    ("सबसे ज़्यादा लीड किस कैंपेन से आई?", "sabse zyada lead kis campaign se aayi"),
    ("फेसबुक या इंस्टाग्राम कौन बेहतर है", "facebook ya instagram kaun behtar hai"),
    ("Which AD performs best?", "which ad performs best"),
])
def test_normalize_maps_devanagari_and_case(question, expected):
    assert lang.normalize(question) == expected


def test_language_detection():
    assert lang.lang_of("सबसे अच्छा ऐड कौन सा है") == "hi"
    assert lang.lang_of("kaunsa ad sabse accha hai") == "hinglish"
    assert lang.lang_of("Which ad performs best?") == "en"
    assert lang.lang_of("do it now") == "en"


def test_redact_removes_phone_email_and_id_numbers():
    out = service.redact(f"call {PHONE} or +91 {PHONE}, mail a.b@x.com, aadhaar 1234 5678 9012")
    assert PHONE not in out and "a.b@x.com" not in out and "1234 5678 9012" not in out


def test_cap_reason(monkeypatch):
    from tests.conftest import make_settings

    s = make_settings("postgresql+psycopg://x:y@127.0.0.1:1/z", chat_claude_daily_calls=3, chat_claude_5h_calls=2,
                      chat_claude_daily_tokens=1000, chat_claude_5h_tokens=500)
    base = {"calls_day": 0, "calls_5h": 0, "tokens_day": 0, "tokens_5h": 0}
    assert service.cap_reason(s, base) is None
    assert service.cap_reason(s, {**base, "calls_5h": 2}) == "5h"
    assert service.cap_reason(s, {**base, "calls_day": 3}) == "day"
    assert service.cap_reason(s, {**base, "tokens_5h": 500}) == "5h"
    assert service.cap_reason(s, {**base, "tokens_day": 1000}) == "day"
    assert service.cap_reason(make_settings("postgresql+psycopg://x:y@127.0.0.1:1/z", chat_claude_enabled=False), base) == "off"


def test_claude_answer_is_brand_checked_and_redacted():
    data = {"answer": f"Try these. Call {PHONE}.", "bullets": ["Use local language"],
            "options": [{"text": "Guaranteed income every month!"}, {"text": "Bring banking to your village"}]}
    _, cards = service.answer_cards(None, data, "en")  # type: ignore[arg-type]
    card = cards[0]
    assert card["type"] == "claude" and PHONE not in card["text"]
    assert card["options"][0]["flags"] and not card["options"][1]["flags"]


# ===================================================================================== database helpers
def _seed_ads(connection) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        rows = [("ad_best", "Bank Sakhi Gujarat", "Sakhi video", 1200.0, 6, 40000, 900,
                 [{"publisher_platform": "facebook", "spend": 800, "impressions": 30000, "clicks": 700},
                  {"publisher_platform": "instagram", "spend": 400, "impressions": 10000, "clicks": 200}]),
                ("ad_cheap", "ESAF Zero Investment", "ESAF carousel", 300.0, 3, 20000, 500,
                 [{"publisher_platform": "instagram", "spend": 300, "impressions": 20000, "clicks": 500}]),
                ("ad_idle", "ESAF Zero Investment", "Idle ad", 0.0, 0, 0, 0, [])]
        for ad_id, campaign, name, spend, leads, imps, clicks, platform in rows:
            s.add(AdsMetaAd(workspace_id=DEV_WORKSPACE, ad_id=ad_id, campaign_id=f"c_{campaign[:4]}", campaign_name=campaign, status="ACTIVE",
                            channel="lead_form", ad_name=name, metrics={"spend": spend, "impressions": imps, "clicks": clicks, "leads": leads},
                            breakdowns={"platform": platform}, last_seen_at=utcnow()))
            for n in range(leads):
                s.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id=f"{ad_id}_{n}", ad_id=ad_id, created_time="2026-12-20T10:00:00+0530",
                              platform=("facebook" if ad_id == "ad_best" and n < 4 else "instagram"), name=f"Person {n}", phone=PHONE,
                              qualification_status="sbi_strong" if n == 0 else None))
        s.commit()


def _ask(client, question: str) -> dict:
    res = client.post(api("/chat/ask"), json={"question": question})
    assert res.status_code == 200, res.text
    return res.json()


def _beat(connection, age_seconds: float = 0) -> None:
    connection.execute(text("INSERT INTO worker_heartbeats (name, last_seen_at, detail) VALUES ('chat_bridge', :t, '{}'::jsonb) "
                            "ON CONFLICT (name) DO UPDATE SET last_seen_at = EXCLUDED.last_seen_at"),
                       {"t": utcnow() - timedelta(seconds=age_seconds)})


def _types(reply: dict) -> list[str]:
    return [c["type"] for c in reply["cards"]]


# ===================================================================================== live answers
def test_summary(client, connection):
    _seed_ads(connection)
    body = client.get(api("/chat/summary")).json()
    snap = body["snapshot"]
    assert snap["ads"] == 3 and snap["ad_leads"] == 9 and snap["spend"] == 1500.0
    assert body["claude"]["online"] is False and body["can"]["manage_agents"] is True


@pytest.mark.parametrize("question", ["Which campaign brought the most leads?", "sabse zyada leads kis campaign se aayi",
                                      "सबसे ज़्यादा लीड किस कैंपेन से आई?"])
def test_campaign_with_most_leads_in_three_languages(client, connection, question):
    _seed_ads(connection)
    reply = _ask(client, question)
    assert reply["tier"] == "instant" and reply["intent"] == "campaigns"
    assert "Bank Sakhi Gujarat" in reply["text"]
    assert reply["lang"] == lang.lang_of(question)
    ranking = next(c for c in reply["cards"] if c["type"] == "ranking" and c["metric"] == "leads")
    assert ranking["items"][0]["name"] == "Bank Sakhi Gujarat"
    assert PHONE not in json.dumps(reply) and PHONE[-4:] not in json.dumps(reply)


def test_best_ad_by_leads_and_by_cost_per_lead(client, connection):
    _seed_ads(connection)
    reply = _ask(client, "Which ad performs best?")
    assert reply["intent"] == "best_ads" and "Sakhi video" in reply["text"]
    cheap = _ask(client, "which ad has the cheapest cost per lead (cpl)?")
    assert cheap["cards"][0]["metric"] == "cpl" and cheap["cards"][0]["items"][0]["name"] == "ESAF carousel"


def test_facebook_vs_instagram_and_spend(client, connection):
    _seed_ads(connection)
    reply = _ask(client, "Facebook ya Instagram, kaun behtar hai?")
    assert reply["intent"] == "platform"
    compare = next(c for c in reply["cards"] if c["type"] == "compare")
    labels = {r["label"]: r for r in compare["rows"]}
    assert labels["Ad kharcha"]["left"] == "₹800" and labels["Ad kharcha"]["right"] == "₹700"
    # Facebook: ₹800 / 4 leads = ₹200; Instagram: ₹700 / 5 leads = ₹140 → Instagram is cheaper per lead.
    assert compare["winner"] == "instagram"
    spend = _ask(client, "How much did we spend on Facebook and Instagram?")
    assert "₹800" in spend["text"] and "₹700" in spend["text"]


def test_lead_source_and_name_masking_by_role(client, viewer_client, connection):
    _seed_ads(connection)
    owner = _ask(client, "which campaign did lead ad:ad_best_0 come from?")
    lead = next(c for c in owner["cards"] if c["type"] == "lead")
    assert lead["campaign"] == "Bank Sakhi Gujarat" and lead["ad"] == "Sakhi video" and lead["name"] == "Person 0"
    assert PHONE[-4:] not in json.dumps(owner)
    viewer = _ask(viewer_client, "which campaign did lead ad:ad_best_0 come from?")
    assert next(c for c in viewer["cards"] if c["type"] == "lead")["name"] is None


def test_no_ads_says_what_to_connect(client):
    reply = _ask(client, "Which ad performs best?")
    assert any(c["type"] == "notice" and c["path"] == "/settings" for c in reply["cards"])


def test_tables_answer_has_live_counts(client, connection):
    _seed_ads(connection)
    reply = _ask(client, "how many tables are in the database and what do they hold?")
    tables = next(c for c in reply["cards"] if c["type"] == "tables")
    rows = {t["table"]: t["rows"] for t in tables["items"]}
    assert rows["ads_meta_ads"] == 3 and rows["ads_leads"] == 9 and tables["total"] > 50


def test_page_question_and_open(client):
    reply = _ask(client, "leads page kholo")
    assert reply["intent"] == "open" and reply["cards"][0]["path"] == "/leads"
    what = _ask(client, "what does the Agents inbox page do?")
    assert what["cards"][0]["type"] == "pages" and what["cards"][0]["items"][0]["path"] == "/agents/inbox"


def test_out_of_scope_is_polite(client):
    reply = _ask(client, "what is the weather in Delhi tomorrow?")
    assert reply["intent"] == "out_of_scope" and reply["tier"] == "instant"


def test_never_publishes_or_replies_from_chat(client):
    for q in ("publish this post now", "reply to all comments", "budget badhao karo"):
        reply = _ask(client, q)
        assert reply["intent"] == "refuse", q
        assert {c.get("path") for c in reply["cards"]} >= {"/agents/inbox"}


# ===================================================================================== confirm before change
def test_agent_toggle_needs_a_confirm_click_and_the_admin_role(client, viewer_client, connection):
    reply = _ask(client, "turn on the reporter agent")
    assert reply["intent"] == "agent_confirm"
    action = next(c for c in reply["cards"] if c["type"] == "confirm")["action"]
    assert action == {"kind": "agent_toggle", "key": "reporter", "enabled": True}
    # Nothing changed yet.
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        row = s.scalars(select(Agent).where(Agent.workspace_id == DEV_WORKSPACE, Agent.key == "reporter")).first()
        assert row is None or row.enabled is False

    # A viewer is told no, and the endpoint refuses too.
    assert _ask(viewer_client, "turn on the reporter agent")["intent"] == "agent_forbidden"
    assert viewer_client.post(api("/chat/confirm"), json={"action": action}).status_code == 403

    done = client.post(api("/chat/confirm"), json={"action": action})
    assert done.status_code == 200, done.text
    assert done.json()["cards"][0]["items"][0]["state"] == "on"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert s.scalars(select(Agent).where(Agent.workspace_id == DEV_WORKSPACE, Agent.key == "reporter")).one().enabled is True
        assert s.scalars(select(ActivityEvent).where(ActivityEvent.workspace_id == DEV_WORKSPACE,
                                                     ActivityEvent.title == "Reporter settings changed")).first() is not None
    # Hindi voice phrasing turns it off again (still only a confirm card).
    off = _ask(client, "reporter एजेंट बंद करो")
    assert off["intent"] == "agent_confirm" and off["cards"][-1]["action"]["enabled"] is False


# ===================================================================================== Claude tier + bridge
def test_creative_question_when_bridge_offline_falls_back(client):
    reply = _ask(client, "Write 3 new ad headlines for Bank Sakhi")
    assert reply["tier"] == "fallback" and reply["reason"] == "offline"
    assert any(c["type"] == "creative" for c in reply["cards"])  # approved templates while Claude is away


def test_caps_block_new_claude_questions(client, connection):
    _beat(connection)
    client.app.state.settings.chat_claude_5h_calls = 1
    first = _ask(client, "Write 3 captions for an ESAF reel")
    assert first["tier"] == "waiting"
    other = _ask(client, "suggest new measures to get more leads in Punjab")  # one per person… and over the 5 h cap
    assert other["tier"] in ("waiting", "fallback")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(text("UPDATE chat_questions SET status='answered', asked_at=now(), input_tokens=10, output_tokens=10"))
        s.commit()
    capped = _ask(client, "suggest new measures to get more leads in Punjab")
    assert capped["tier"] == "fallback" and capped["reason"] == "5h"


def test_bridge_claims_asks_and_ingests(client, client_as, connection, monkeypatch):
    _seed_ads(connection)
    _beat(connection)
    waiting = _ask(client, "Suggest 3 taglines for the Bank Sakhi campaign")
    assert waiting["tier"] == "waiting" and waiting["status"] == "waiting"
    qid = waiting["question_id"]
    poll = client.get(api(f"/chat/questions/{qid}")).json()
    assert poll["tier"] == "waiting"
    # Another member cannot read someone else's question.
    assert client_as("usr-rahul").get(api(f"/chat/questions/{qid}")).status_code == 404

    def session():
        return Session(bind=connection, join_transaction_mode="create_savepoint")

    monkeypatch.setattr(bridge, "_session", session)
    with session() as s:
        row = bridge.claim(s, client.app.state.settings)
        assert row is not None and row.id == qid and row.status == "asking"
        assert "Bank Sakhi Gujarat" in row.prompt and PHONE not in row.prompt
        s.commit()

    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    assert bridge.cmd_prompt(qid) == 0 and "QUESTION:" in out.getvalue()
    cli = {"type": "result", "is_error": False, "result": "",
           "structured_output": {"answer": "Lead with trust in SBI CSP.", "options": [{"text": "Your village, your bank point"}]},
           "usage": {"input_tokens": 900, "output_tokens": 120}, "modelUsage": {}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(cli)))
    assert bridge.cmd_ingest(qid, 0) == 0
    monkeypatch.undo()

    answered = client.get(api(f"/chat/questions/{qid}")).json()
    assert answered["tier"] == "claude" and answered["cards"][0]["type"] == "claude"
    assert answered["cards"][0]["options"][0]["text"] == "Your village, your bank point"
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        row = s.get(ChatQuestion, qid)
        assert row.input_tokens == 900 and row.output_tokens == 120 and row.question is None and row.prompt is None
    # The same question again is a cache hit (no new Claude call).
    again = _ask(client, "Suggest 3 taglines for the Bank Sakhi campaign")
    assert again["tier"] == "cache" and again["cards"][0]["type"] == "claude"


def test_bridge_fails_a_question_over_the_cap(client, connection, monkeypatch):
    _beat(connection)
    waiting = _ask(client, "Write 3 captions for an ESAF reel")
    monkeypatch.setattr(service, "cap_reason", lambda settings, used: "day")
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        assert bridge.claim(s, client.app.state.settings) is None
        s.commit()
    poll = client.get(api(f"/chat/questions/{waiting['question_id']}")).json()
    assert poll["tier"] == "fallback" and poll["reason"] == "day"


def test_lead_attribution_is_read_when_present_and_falls_back_otherwise():
    from types import SimpleNamespace as NS

    from app.chat import live

    plain = NS(platform="instagram", kind="ad", campaign_name="Own name")
    assert live.lead_tab(plain) == "instagram" and live.lead_campaign(plain) == "Own name" and not live.lead_unrecorded(plain)
    bare_ad = NS(platform=None, kind="ad", campaign_name=None)
    # Platform not recorded: still a Meta ad, counted under Facebook as on the Leads page.
    assert live.lead_unrecorded(bare_ad) and live.lead_tab(bare_ad) == "facebook"
    attributed = NS(platform=None, kind="kiosk", campaign_name=None,
                    attribution=NS(counted_under="facebook", certainty="unrecorded", campaign="Bank Sakhi Gujarat", chip="Meta ad", ad=None, evidence=""))
    assert live.lead_tab(attributed) == "facebook" and live.lead_unrecorded(attributed)
    assert live.lead_campaign(attributed) == "Bank Sakhi Gujarat"


# ===================================================================================== platform counts = Leads page
def _seed_unrecorded(connection) -> None:
    """On top of _seed_ads: 3 lead-form leads Meta gave no platform for, and Kiosk applicants from a Bank Sakhi lead import
    and an fbclid-only link (both platform not recorded), one tagged ig, one Google Ads."""
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        for n in range(3):
            s.add(AdsLead(workspace_id=DEV_WORKSPACE, meta_lead_id=f"ad_best_x{n}", ad_id="ad_best", created_time="2026-12-21T10:00:00+0530",
                          platform=None, name=f"Unrecorded {n}", phone=PHONE))
        for sid, src, med, tier in (("701", "Bank Sakhi", "lead_import", "none"), ("702", "", "", "fbclid_only"),
                                    ("703", "ig", "paid_social", "campaign_matched"), ("704", "googleads", "cpc", "none")):
            s.add(AdsWebsiteSignup(workspace_id=DEV_WORKSPACE, signup_id=sid, submitted_at="2026-12-22T10:00:00+05:30",
                                   utm_source=src, utm_medium=med, utm_campaign="", attribution_tier=tier, extra={}))
        s.commit()


@pytest.mark.parametrize("question", ["Facebook vs Instagram, which is better?", "Facebook ya Instagram, kaun behtar hai?"])
def test_chat_platform_counts_equal_the_leads_page(client, connection, question):
    _seed_ads(connection)
    _seed_unrecorded(connection)
    page = client.get(api("/leads/unified?pageSize=200")).json()
    fb, ig, unrecorded = page["counts"]["facebook"], page["counts"]["instagram"], page["attributionCounts"]["facebookUnrecorded"]
    confirmed = page["attributionCounts"]["facebookExact"] + page["attributionCounts"]["facebookTagged"]
    # Facebook: 4 lead-form leads + 3 unrecorded lead-form + Bank Sakhi + fbclid. Instagram: 5 lead-form + the ig applicant
    # (exact), plus the workspace's own organic Instagram leads.
    assert (fb, unrecorded, confirmed, page["attributionCounts"]["instagramExact"]) == (9, 5, 4, 6) and ig >= 6

    reply = _ask(client, question)
    assert reply["intent"] == "platform"
    compare = next(c for c in reply["cards"] if c["type"] == "compare")
    leads_row = next(r for r in compare["rows"] if r["label"] in ("All leads", "Saari leads"))
    assert (leads_row["left"], leads_row["right"]) == (f"{fb:,}", f"{ig:,}")
    assert "9 = 4 confirmed + 5 platform" in leads_row["hint"]
    notice = next(c for c in reply["cards"] if c["type"] == "notice" and "confirmed" in c["title"])
    assert notice["title"].startswith("Facebook 9 = 4 confirmed + 5 platform")
    if reply["lang"] == "en":
        assert "counted under Facebook, as on the Leads page" in notice["text"] and "approximate" in notice["text"]
    # Spend stays from Meta's placement breakdown (ads_meta_ads via platform_split).
    labels = {r["label"]: r for r in compare["rows"]}
    spend = labels.get("Ad spend") or labels["Ad kharcha"]
    assert (spend["left"], spend["right"]) == ("₹800", "₹700")

    # Every other answer that counts leads by platform follows the same rule.
    snap = client.get(api("/chat/summary")).json()["snapshot"]
    assert (snap["leads_facebook"], snap["leads_instagram"], snap["leads_facebook_unrecorded"]) == (fb, ig, unrecorded)
    assert snap["leads"] == page["counts"]["all"] and snap["leads_kiosk"] == page["counts"]["kiosk"]
    tiles = {t["label"]: t for t in next(c for c in _ask(client, "Which campaign brought the most leads?")["cards"]
                                         if c["type"] == "stats")["tiles"]}
    assert (tiles["Facebook"]["value"], tiles["Instagram"]["value"]) == (f"{fb:,}", f"{ig:,}")
    assert tiles["Facebook"]["hint"].startswith("9 = 4 confirmed")
    lead = _ask(client, "which campaign did lead ad:ad_best_x0 come from?")
    assert any(c["type"] == "notice" and "counted under Facebook" in c["text"] for c in lead["cards"])
