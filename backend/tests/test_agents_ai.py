"""Agents' AI is an exception handler only: the normal path never calls AI; only cases the rules cannot handle do, with
limits, a 7-day cache, PII masking, template fallback, compliance on every AI output, and markers on every action.

AI is a fake provider (``agent_ai.provider_factory_override``) or the fake ``claude`` script — never the real CLI."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import runner
from app.agents.base import AgentContext
from app.agents.registry import AGENTS
from app.ai import agent_ai, limits
from app.ai.agent_ai import LIMIT_NOTE, AgentAI
from app.ai.errors import AIRateLimitedError
from app.ai.providers import ProviderResult
from app.ai.schemas import ReplyDraft
from app.core.tenancy import bind_workspace
from app.models import AgentAction, AIResponseCache, AIUsageRecord, InstagramComment, InstagramConnection, InstagramMedia, InstagramToken
from app.services.common import utcnow
from app.services.instagram.crypto import TokenCipher

from .conftest import DEV_WORKSPACE, api, make_settings
from .fake_claude import make_fake_cli
from .test_ai_claude_cli import FakeRedis

MODEL = "claude-haiku-5-5"


class FakeProvider:
    name = "claude_cli"
    model = MODEL

    def __init__(self) -> None:
        self.responses: dict[str, Any] = {}
        self.calls: list[dict[str, Any]] = []

    def complete_structured(self, *, system, user, schema_name, schema, max_output_tokens):
        self.calls.append({"system": system, "user": user, "schema": schema_name})
        answer = self.responses.get(schema_name)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise AssertionError(f"unexpected AI call for {schema_name}")
        return ProviderResult(data=answer, model=MODEL, input_tokens=50, output_tokens=10, latency_ms=5, calls=1, cost_usd=0.001)

    def close(self) -> None:
        pass


@pytest.fixture
def fake_ai(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setitem(agent_ai.provider_factory_override, "factory", lambda settings, model: provider)
    return provider


@pytest.fixture
def cli(tmp_path):
    return make_fake_cli(tmp_path / "cli")


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


def ai_settings(db_url, cli, **overrides):
    # Synthetic test data only: external processing of customer text is approved for these tests.
    return make_settings(db_url, ai_provider="claude_cli", ai_cli_path=str(cli.path), **{"ai_customer_data_approved": True, **overrides})


def make_ai(ws, settings, key="engagement_responder", *, ai_on=True, limits_patch=None, run=None) -> AgentAI:
    agent = AGENTS[key]
    row = runner.ensure_agents(ws, DEV_WORKSPACE)[key]
    row.settings = {**(row.settings or {}), "ai": ai_on}
    lim = {**runner.effective_limits(agent, row), **(limits_patch or {})}
    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow(), agent=row, run=run, limits=lim)
    return AgentAI.for_run(ctx, agent)


def ask_reply(ai: AgentAI, text: str = "hello"):
    return ai.ask(system="sys", payload={"comment": text}, schema=ReplyDraft)


GOOD_REPLY = {"reply": "Namaste {name}! Bio ke link par form bharein, hamari team sampark karegi.", "intent": "application", "confidence": 0.9}


def usage(ws, outcome=None) -> int:
    q = select(func.count()).select_from(AIUsageRecord)
    if outcome:
        q = q.where(AIUsageRecord.outcome == outcome)
    return ws.scalar(q) or 0


# =============================================================================================== AgentAI
def test_cache_hit_costs_nothing(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    ai = make_ai(ws, ai_settings(db_url, cli))
    first, model = ask_reply(ai, "kaise apply karein")
    second, _ = ask_reply(make_ai(ws, ai_settings(db_url, cli)), "kaise apply karein")
    assert first and second and first.reply == second.reply and model == MODEL
    assert len(fake_ai.calls) == 1
    assert usage(ws, "ok") == 1 and usage(ws, limits.CACHE_HIT) == 1
    entry = ws.scalar(select(AIResponseCache))
    assert entry.hits == 1 and entry.expires_at - entry.created_at >= timedelta(days=6, hours=23)


def test_daily_limit_falls_back_to_template_with_a_note(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    ai = make_ai(ws, ai_settings(db_url, cli, ai_daily_call_limit=1))
    assert ask_reply(ai, "one")[0] is not None
    assert ask_reply(ai, "two") == (None, None)
    assert ask_reply(ai, "three") == (None, None)
    assert len(fake_ai.calls) == 1 and LIMIT_NOTE in ai.notes and ai.exhausted
    assert ai.stats["aiNeeded"] == 3 and ai.stats["aiUsed"] == 1 and ai.stats["aiFallback"] == 2


def test_hourly_limit(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    ai = make_ai(ws, ai_settings(db_url, cli, ai_hourly_call_limit=2))
    assert ask_reply(ai, "a")[0] and ask_reply(ai, "b")[0]
    assert ask_reply(ai, "c") == (None, None) and LIMIT_NOTE in ai.notes and len(fake_ai.calls) == 2


def test_per_agent_daily_limit(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    settings = ai_settings(db_url, cli)
    ai = make_ai(ws, settings, limits_patch={"aiDailyLimit": 1})
    assert ask_reply(ai, "a")[0] and ask_reply(ai, "b") == (None, None)
    # Another agent still has its own allowance.
    other = make_ai(ws, settings, "lead_followup")
    fake_ai.responses["LeadFields"] = {"pincode": None, "educationLevel": "12th", "educationAtLeast12th": True, "canInvest": None, "confidence": 0.9}
    from app.ai.schemas import LeadFields

    assert other.ask(system="s", payload={"x": 1}, schema=LeadFields)[0] is not None


def test_redis_counters_enforce_the_limits(ws, db_url, cli, fake_ai, monkeypatch):
    redis = FakeRedis()
    monkeypatch.setitem(limits.redis_override, "redis://fake:6379/0", redis)
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    ai = make_ai(ws, ai_settings(db_url, cli, redis_url="redis://fake:6379/0", ai_hourly_call_limit=1))
    assert ask_reply(ai, "a")[0] and ask_reply(ai, "b") == (None, None)
    assert any(":h:" in k and v == "1" for k, v in redis.data.items()) and len(fake_ai.calls) == 1


def test_provider_error_uses_template_once_no_retry_storm(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = AIRateLimitedError("The Claude subscription usage limit is reached.")
    ai = make_ai(ws, ai_settings(db_url, cli))
    assert ask_reply(ai, "a") == (None, None) and ask_reply(ai, "b") == (None, None)
    assert len(fake_ai.calls) == 1 and LIMIT_NOTE in ai.notes and usage(ws, "rate_limited") == 1


def test_off_demo_and_unconfigured_never_call(ws, db_url, cli, fake_ai, tmp_path):
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    assert ask_reply(make_ai(ws, ai_settings(db_url, cli), ai_on=False)) == (None, None)
    ai = make_ai(ws, ai_settings(db_url, cli))
    assert ai.ask(system="s", payload={"comment": "x"}, schema=ReplyDraft, demo=True) == (None, None)
    unconfigured = make_settings(db_url, ai_provider="claude_cli")  # tests never discover a real CLI
    assert not unconfigured.ai_enabled
    assert ask_reply(make_ai(ws, unconfigured)) == (None, None)
    assert ask_reply(make_ai(ws, make_settings(db_url))) == (None, None)  # AI_PROVIDER=none
    assert fake_ai.calls == [] and usage(ws) == 0


def test_pii_is_masked_before_sending(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    ask_reply(make_ai(ws, ai_settings(db_url, cli)), "call 9876543210 or mail asha@example.com, aadhaar 2345 6789 0123")
    sent = fake_ai.calls[0]["user"]
    assert "9876543210" not in sent and "asha@example.com" not in sent and "2345 6789 0123" not in sent
    assert "[phone]" in sent and "[email]" in sent


def test_customer_data_is_not_sent_without_approval_and_handles_are_masked(ws, db_url, cli, fake_ai):
    """X-1 / D-2: agent AI works on customer text, so it needs AI_CUSTOMER_DATA_APPROVED; @handles never reach the model."""
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    blocked = make_ai(ws, ai_settings(db_url, cli, ai_customer_data_approved=False))
    assert ask_reply(blocked, "hello") == (None, None)
    assert fake_ai.calls == [] and usage(ws) == 0
    assert any("not approved for customer data" in note for note in blocked.notes)

    ask_reply(make_ai(ws, ai_settings(db_url, cli)), "ping @asha.k_99 about the form")
    sent = fake_ai.calls[0]["user"]
    assert "asha.k_99" not in sent and "[handle]" in sent


def test_run_usage_through_the_fake_cli(ws, db_url, cli):
    """End to end with the real provider class and the fake ``claude`` script: tokens and equivalent cost on the run."""
    from app.models import AgentRun

    cli.set("ok", data=GOOD_REPLY)
    run = AgentRun(id="agr_aitest01", workspace_id=DEV_WORKSPACE, agent_key="engagement_responder", trigger="manual", status="running",
                   counts={}, context_snapshot={})
    ws.add(run)
    ws.flush()
    ai = make_ai(ws, ai_settings(db_url, cli), run=run)
    out, model = ask_reply(ai, "kaise judein")
    assert out and model == MODEL and len(cli.calls()) == 1
    assert (run.ai_input_tokens, run.ai_output_tokens) == (105, 20) and float(run.ai_cost_usd) == pytest.approx(0.0012)


# ========================================================================================= engagement
ENG_BASE = {"observedAt": "2026-12-02T06:00:00+00:00", "handledTargetIds": [], "repliesToday": 0,
            "settings": {"daily_reply_cap": 40, "min_confidence": 0.6, "lookback_days": 7}, "templates": {}}


def ig_item(cid: str, text: str) -> dict[str, Any]:
    return {"platform": "instagram", "id": cid, "text": text, "author": "asha", "account": "@eko", "canReply": True, "stored": None}


def assist_all(ai: AgentAI, key: str, snapshot: dict[str, Any]):
    agent = AGENTS[key]
    proposals = agent.plan(None, snapshot)
    for p in proposals:
        runner._ai_step(ai, agent, p, snapshot)
    return {p.fingerprint: p for p in proposals}


def ev(p, label):
    return next((e["value"] for e in p.evidence if e["label"] == label), None)


def test_engagement_normal_path_never_calls_ai(ws, db_url, cli, fake_ai):
    ai = make_ai(ws, ai_settings(db_url, cli))
    out = assist_all(ai, "engagement_responder", {**ENG_BASE, "items": [ig_item("c1", "Kya main eligible hoon? documents kya chahiye"),
                                                                         ig_item("c2", "Yeh fraud hai, paisa nahi mila")]})
    assert fake_ai.calls == [] and ai.stats["aiNeeded"] == 0
    assert ev(out["reply:instagram:c1"], "Written by") == "Template" and ev(out["reply:instagram:c1"], "AI reason") is None
    assert out["task:instagram:c2"].ai_request is None  # complaints never go to AI


def test_engagement_unknown_intent_gets_an_ai_reply(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    ai = make_ai(ws, ai_settings(db_url, cli))
    out = assist_all(ai, "engagement_responder", {**ENG_BASE, "items": [ig_item("c3", "bhai ye wala kaam mere liye theek rahega kya")]})
    p = out["reply:instagram:c3"]
    assert p.kind == "reply_instagram_comment" and p.payload["message"].startswith("Namaste asha!")
    assert ev(p, "Written by") == f"AI-assisted ({MODEL})" and ev(p, "AI reason") == "intent unknown"
    assert p.payload["aiReason"] == "intent unknown" and len(fake_ai.calls) == 1
    assert "asha" not in fake_ai.calls[0]["user"]  # the author's name is never sent


def test_engagement_low_ai_confidence_keeps_the_task(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = {**GOOD_REPLY, "confidence": 0.3}
    out = assist_all(make_ai(ws, ai_settings(db_url, cli)), "engagement_responder",
                     {**ENG_BASE, "items": [ig_item("c4", "hmm ok dekhte hain")]})
    p = out["task:instagram:c4"]
    assert p.kind == "create_task" and "AI draft" in p.payload["body"] and p.payload["draftReply"].startswith("Namaste")


def test_engagement_ai_off_or_banned_claims_fall_back_to_the_task(ws, db_url, cli, fake_ai):
    snapshot = {**ENG_BASE, "items": [ig_item("c5", "bhai ye wala kaam mere liye theek rahega kya")]}
    out = assist_all(make_ai(ws, ai_settings(db_url, cli), ai_on=False), "engagement_responder", snapshot)
    assert out["task:instagram:c5"].kind == "create_task" and ev(out["task:instagram:c5"], "Written by") == "Template" and fake_ai.calls == []
    fake_ai.responses["ReplyDraft"] = {**GOOD_REPLY, "reply": "Guaranteed income of 50000 every month, no risk!"}
    ai = make_ai(ws, ai_settings(db_url, cli))
    out = assist_all(ai, "engagement_responder", snapshot)
    p = out["task:instagram:c5"]
    assert p.kind == "create_task" and "Guaranteed" not in str(p.payload) and ev(p, "Written by") == "Template"
    assert "AI reply failed compliance, used template" in ai.notes


def test_engagement_other_language_goes_to_ai(ws, db_url, cli, fake_ai):
    fake_ai.responses["ReplyDraft"] = {**GOOD_REPLY, "reply": "நன்றி {name}! Please fill the form at the link in our bio."}
    out = assist_all(make_ai(ws, ai_settings(db_url, cli)), "engagement_responder",
                     {**ENG_BASE, "items": [ig_item("c6", "நான் CSP kiosk தொடங்க விரும்புகிறேன்")]})
    p = out["reply:instagram:c6"]
    assert ev(p, "AI reason") == "language not Hindi, Hinglish or English"




def test_engagement_end_to_end_run_records_ai_counts_and_notes(ws, db_url, cli, fake_ai):
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    settings = ai_settings(db_url, cli, ai_hourly_call_limit=1, instagram_app_id="1234567890", instagram_app_secret="test-instagram-app-secret-0001",
                           instagram_redirect_uri="http://localhost:8100/api/v1/integrations/instagram/callback", instagram_graph_api_version="v26.0",
                           instagram_token_encryption_key=key)
    fake_ai.responses["ReplyDraft"] = GOOD_REPLY
    row = runner.ensure_agents(ws, DEV_WORKSPACE)["engagement_responder"]
    row.enabled, row.autonomy_level = True, 1
    conn = InstagramConnection(id="igc_ai1", workspace_id=DEV_WORKSPACE, ig_user_id="ig-ai1", username="ekoindia", status="connected",
                               granted_scopes=["instagram_business_basic", "instagram_business_manage_insights", "instagram_business_manage_comments"],
                               connected_at=utcnow() - timedelta(days=5))
    ws.add(conn)
    ws.flush()
    ciphertext, version = TokenCipher(key, 1).encrypt("IG-TEST-TOKEN")
    ws.add(InstagramToken(connection_id=conn.id, workspace_id=DEV_WORKSPACE, ciphertext=ciphertext, key_version=version, issued_at=utcnow()))
    ws.add(InstagramMedia(id="igm_ai1", workspace_id=DEV_WORKSPACE, connection_id=conn.id, ig_media_id="m1", first_seen_at=utcnow(), last_seen_at=utcnow()))
    ws.flush()
    now = utcnow()
    for cid, text in (("igcm_ai1", "Kya main eligible hoon? documents kya chahiye"), ("igcm_ai2", "bhai ye kaam mere liye theek rahega kya"),
                      ("igcm_ai3", "acha hai par samjha nahi poora")):
        ws.add(InstagramComment(id=cid, workspace_id=DEV_WORKSPACE, connection_id=conn.id, media_id="igm_ai1", ig_comment_id=f"ig-{cid}",
                                text=text, username="asha_k", commented_at=now - timedelta(hours=1), first_seen_at=now, last_seen_at=now))
    ws.flush()
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "engagement_responder")
    assert run.status == "succeeded", run.error
    actions = {a.target_id: a for a in ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id))}
    assert actions["igcm_ai1"].kind == "reply_instagram_comment" and actions["igcm_ai1"].payload["template"] == "eligibility/hinglish"
    ai_written = [a for a in actions.values() if any(e.get("value") == f"AI-assisted ({MODEL})" for e in a.evidence)]
    templated = [a for a in actions.values() if a.payload.get("writtenBy") == "template"]
    assert len(ai_written) == 1 and len(templated) == 1  # hourly limit 1: the second exception keeps its template
    assert run.counts["aiNeeded"] == 2 and run.counts["aiUsed"] == 1 and run.counts["aiFallback"] == 1
    assert LIMIT_NOTE in run.context_snapshot["notes"] and run.context_snapshot["harness"]["ai"]["model"] == MODEL
    assert run.ai_input_tokens == 50 and run.ai_output_tokens == 10 and len(fake_ai.calls) == 1


# ========================================================================================= lead follow-up
LEAD_BASE = {"observedAt": "2026-12-02T06:00:00+00:00", "callers": [{"id": "tm_eval", "name": "Caller"}], "assignCount": 0, "dmReady": False,
             "quietNow": False, "leadsTouchedToday": [], "maxLeadsPerDay": 50, "settings": {"templates": {}}}
LEAD = {"key": "ad:ai1", "platform": "facebook", "qualification": "needs_info", "pincodeMatch": True, "educationOk": None, "canInvest": True,
        "language": "hi", "history": [], "isDemo": False}


def test_lead_routine_message_is_never_ai(ws, db_url, cli, fake_ai):
    out = assist_all(make_ai(ws, ai_settings(db_url, cli), "lead_followup"), "lead_followup", {**LEAD_BASE, "leads": [LEAD]})
    p = out["lf:ad:ai1:ask:education:first"]
    assert p.kind == "create_call_task" and p.ai_request is None and ev(p, "Written by") == "Template" and fake_ai.calls == []


def test_lead_unreadable_answer_is_read_by_ai(ws, db_url, cli, fake_ai):
    fake_ai.responses["LeadFields"] = {"pincode": None, "educationLevel": "Intermediate", "educationAtLeast12th": True, "canInvest": None, "confidence": 0.9}
    lead = {**LEAD, "unreadable": {"education": "inter pass hu, mob 9876543210"}}
    out = assist_all(make_ai(ws, ai_settings(db_url, cli), "lead_followup"), "lead_followup", {**LEAD_BASE, "leads": [lead]})
    p = out["lf:ad:ai1:ask:education:first"]
    assert p.kind == "create_call_task" and p.payload["title"].startswith("Confirm details")
    assert "12th or higher" in ev(p, "AI read education") and ev(p, "AI reason") == "education answer unreadable by rules"
    assert "9876543210" not in fake_ai.calls[0]["user"]


def test_lead_ai_low_confidence_or_demo_keeps_the_template(ws, db_url, cli, fake_ai):
    fake_ai.responses["LeadFields"] = {"pincode": None, "educationLevel": None, "educationAtLeast12th": True, "canInvest": None, "confidence": 0.4}
    lead = {**LEAD, "unreadable": {"education": "kuch padha hai"}}
    out = assist_all(make_ai(ws, ai_settings(db_url, cli), "lead_followup"), "lead_followup", {**LEAD_BASE, "leads": [lead]})
    p = out["lf:ad:ai1:ask:education:first"]
    assert p.payload["title"].startswith("Call") and ev(p, "Written by") == "Template"
    fake_ai.calls.clear()
    demo = {**lead, "key": "ig:demo1", "isDemo": True}
    assist_all(make_ai(ws, ai_settings(db_url, cli), "lead_followup"), "lead_followup", {**LEAD_BASE, "leads": [demo]})
    assert fake_ai.calls == []


# ======================================================================================= compliance guard
def cg_item(text: str) -> dict[str, Any]:
    return {"type": "facebook_post", "id": "fbpo_ai", "label": "Scheduled Facebook post", "channel": "post", "text": text}


def test_compliance_uncertain_text_gets_an_ai_second_opinion_but_blocks_stay(ws, db_url, cli, fake_ai):
    fake_ai.responses["ComplianceOpinion"] = {"verdict": "ok", "reason": "Only the bank's short name is used.", "confidence": 0.8}
    ai = make_ai(ws, ai_settings(db_url, cli), "compliance_guard")
    out = assist_all(ai, "compliance_guard", {"items": [cg_item("Open an ESAF Bank account point in your village")], "rules": []})
    [flag] = out.values()
    assert flag.ai_request and any(e["label"].startswith("Warning: AI second opinion") for e in flag.evidence)
    assert flag.payload["findings"]  # the rule's warning is kept even though AI said ok
    fake_ai.calls.clear()
    out = assist_all(ai, "compliance_guard", {"items": [cg_item("Guaranteed income! Government job with no risk")], "rules": []})
    assert all(p.ai_request is None for p in out.values()) and fake_ai.calls == []  # a block never goes to AI
    clean = assist_all(ai, "compliance_guard", {"items": [cg_item("Become an SBI CSP with Eko.")], "rules": []})
    assert clean == {} and fake_ai.calls == []


# ======================================================================== post captions (creative studio)
# Captions moved from the Content scheduler to the Creative studio on 2026-12-25 (docs/AGENTS_PLAN.md §2b phase 3):
# the same template-first rule, AI only when no caption template passes compliance.
CAP_WAITING = [{"platform": "instagram", "slotKey": f"ig:igc_ai:2026-12-0{d}T19", "scheduledAt": f"2026-12-0{d}T13:30:00+00:00",
                "dayName": day, "connectionId": "igc_ai", "account": "@eval"} for d, day in ((3, "Thursday"), (4, "Friday"), (5, "Saturday"))]
CAP_BASE = {"observedAt": "2026-12-02T01:30:00+00:00", "drafts": [], "angleStats": {}, "fatiguedCampaigns": [],
            "waitingForCaption": CAP_WAITING}


def test_creative_studio_captions_use_templates_and_ai_only_without_a_fitting_template(ws, db_url, cli, fake_ai):
    from app.agents.creative_studio import DEFAULT_CAPTION_TEMPLATES

    ai = make_ai(ws, ai_settings(db_url, cli), "creative_studio")
    out = assist_all(ai, "creative_studio", {**CAP_BASE, "captionTemplates": DEFAULT_CAPTION_TEMPLATES})
    assert {p.kind for p in out.values()} == {"write_post_caption"} and len(out) == 3 and fake_ai.calls == []
    fake_ai.responses["CaptionDraft"] = {"caption": "Open an SBI CSP with Eko in your village and serve your neighbours. Link in bio. #EkoIndia #SBICSP"}
    bad_only = {**CAP_BASE, "captionTemplates": [{"key": "bad", "text": "Guaranteed income for everyone! Link in bio."}]}
    out = assist_all(ai, "creative_studio", bad_only)
    captions = [p for p in out.values() if p.kind == "write_post_caption"]
    assert len(captions) == 3 and all(p.payload["caption"].startswith("Open an SBI CSP") for p in captions)
    assert ev(captions[0], "AI reason") == "no caption template fits (all fail compliance)"
    assert len(fake_ai.calls) == len(captions)  # one per waiting post…
    again = assist_all(make_ai(ws, ai_settings(db_url, cli), "creative_studio"), "creative_studio", bad_only)
    assert len(again) == len(out) and len(fake_ai.calls) == len(captions)  # …and the next run is answered from the cache


def test_creative_studio_ai_caption_with_banned_claims_is_dropped(ws, db_url, cli, fake_ai):
    fake_ai.responses["CaptionDraft"] = {"caption": "Pakki kamai, guaranteed income every month with Eko! Link in bio. #EkoIndia"}
    ai = make_ai(ws, ai_settings(db_url, cli), "creative_studio")
    out = assist_all(ai, "creative_studio", {**CAP_BASE, "captionTemplates": []})
    assert {p.kind for p in out.values()} == {"create_task"} and "guaranteed" not in str([p.payload for p in out.values()]).lower()
    assert "AI caption failed compliance, used template" in ai.notes


# ====================================================================================== creative studio
def test_creative_studio_ai_only_when_every_template_fails(ws, db_url, cli, fake_ai):
    from app.agents.creative_studio import ANGLES, DEFAULT_SETTINGS

    stats = {a: {"ads": 0, "spend": 0.0, "results": 0, "quality": 0} for a in ANGLES}
    draft = {"draftId": "ads_ai1", "campaignId": "cmp-ai", "campaignName": "AI test", "language": "english", "angle": "general_opportunity",
             "districts": ["Testpur"], "variantTemplates": [], "variantAngles": [], "metaCampaignId": None, "isDemo": False}
    base = {"observedAt": "2026-12-03T04:30:00+00:00", "fatiguedCampaigns": {}, "angleStats": stats, "drafts": [draft]}
    ai = make_ai(ws, ai_settings(db_url, cli), "creative_studio")
    out = assist_all(ai, "creative_studio", {**base, "settings": DEFAULT_SETTINGS})
    assert {p.kind for p in out.values()} == {"add_draft_variant"} and fake_ai.calls == []

    broken = [{**t, "ctaText": "Check Eligibility"} for t in DEFAULT_SETTINGS["templates"]]
    fake_ai.responses["CopyVariants"] = {"variants": [
        {"headline": "Guaranteed income now", "primaryText": "Guaranteed income with no risk at all, join today.", "description": "No risk"},
        {"headline": "Serve your own area", "primaryText": "Bring SBI CSP banking services to your neighbours with Eko.", "description": "Training included"},
        {"headline": "Check Eligibility today", "primaryText": "Check Eligibility for the SBI CSP kiosk programme.", "description": "Apply"}]}
    out = assist_all(ai, "creative_studio", {**base, "settings": {**DEFAULT_SETTINGS, "templates": broken}})
    [p] = out.values()
    assert p.kind == "add_draft_variant" and p.payload["headline"] == "Serve your own area" and p.payload["aiAlternatives"] == []
    assert ev(p, "AI reason") == "every template fails the guardrails or compliance" and ev(p, "Written by") == f"AI-assisted ({MODEL})"

    fake_ai.responses["CopyVariants"] = {"variants": [fake_ai.responses["CopyVariants"]["variants"][0]]}
    ai2 = make_ai(ws, ai_settings(db_url, cli), "creative_studio")
    out = assist_all(ai2, "creative_studio", {**base, "drafts": [{**draft, "draftId": "ads_ai2", "districts": ["Otherpur"]}], "settings": {**DEFAULT_SETTINGS, "templates": broken}})
    [p] = out.values()
    assert p.kind == "create_task" and "AI ad copy failed the guardrails or compliance, used template" in ai2.notes


# ========================================================================================= ops watchdog
OPS_EMPTY = {"observedAt": "2026-12-02T06:00:00+00:00", "instagram": [], "facebookPages": [], "instagramSyncRuns": [], "adsSyncRuns": [],
             "metaAds": {"configured": False, "lastSuccessAt": None, "adCount": 0, "liveAds": 0},
             "heartbeats": {"backgroundConfigured": False}}


def test_ops_watchdog_explains_only_unknown_codes_and_is_off_by_default(ws, db_url, cli, fake_ai):
    fake_ai.responses["ErrorExplanation"] = {"explanation": "Meta's servers were overloaded; the next sync usually works."}
    runs = [{"id": "adsr_ai", "kind": "meta", "status": "failed", "queuedAt": "2026-12-02T05:00:00+00:00", "errorCode": "OAuthException_2"}]
    settings = ai_settings(db_url, cli)
    row = runner.ensure_agents(ws, DEV_WORKSPACE)["ops_watchdog"]
    ctx = AgentContext(db=ws, settings=settings, workspace_id=DEV_WORKSPACE, now=utcnow(), agent=row, limits=runner.effective_limits(AGENTS["ops_watchdog"], row))
    default_ai = AgentAI.for_run(ctx, AGENTS["ops_watchdog"])
    out = assist_all(default_ai, "ops_watchdog", {**OPS_EMPTY, "adsSyncRuns": runs})
    assert not default_ai.enabled and fake_ai.calls == [] and ev(out["ads_sync_failed:meta"], "Written by") == "Template"
    out = assist_all(make_ai(ws, settings, "ops_watchdog"), "ops_watchdog", {**OPS_EMPTY, "adsSyncRuns": runs})
    assert "Possible meaning (AI" in out["ads_sync_failed:meta"].payload["body"]
    fake_ai.calls.clear()
    known = [{**runs[0], "errorCode": "token_expired"}]
    out = assist_all(make_ai(ws, settings, "ops_watchdog"), "ops_watchdog", {**OPS_EMPTY, "adsSyncRuns": known})
    assert out["ads_sync_failed:meta"].ai_request is None and fake_ai.calls == []


def test_agents_that_never_use_ai():
    # content_scheduler since 2026-12-25: captions (and their AI fallback) moved to creative_studio.
    for key in ("reporter", "ads_watchdog", "campaign_planner", "funnel_roi", "content_scheduler", "goal_keeper", "link_keeper",
                "ad_launcher", "dm_responder"):
        assert not AGENTS[key].ai_capable and "aiDailyLimit" not in AGENTS[key].limits()
    for key in ("engagement_responder", "lead_followup", "compliance_guard", "creative_studio", "ops_watchdog"):
        assert AGENTS[key].ai_capable and AGENTS[key].limits()["aiDailyLimit"] == 20


def test_golden_cases_still_pass_without_ai():
    from app.agents.service import _check

    for key in ("engagement_responder", "lead_followup", "compliance_guard", "content_scheduler", "creative_studio", "ops_watchdog"):
        agent = AGENTS[key]
        for case in agent.golden_cases():
            ok, failures, _ = _check(agent, case["input"], case["expected"])
            assert ok, (key, case["name"], failures)


# ============================================================================================ API / UI data
def test_api_ai_toggle_limit_and_metrics(client, connection):
    r = client.patch(api("/agents/engagement_responder"), json={"settings": {"ai": False}, "limits": {"aiDailyLimit": 5}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ai"]["enabled"] is False and body["ai"]["dailyLimit"] == 5 and body["ai"]["capable"] is True
    assert client.patch(api("/agents/engagement_responder"), json={"settings": {"ai": "yes"}}).status_code == 422
    assert client.patch(api("/agents/reporter"), json={"settings": {"ai": True}}).status_code == 422
    assert client.patch(api("/agents/reporter"), json={"limits": {"aiDailyLimit": 3}}).status_code == 422
    agents = {a["key"]: a for a in client.get(api("/agents")).json()}
    assert agents["reporter"]["ai"]["capable"] is False and agents["lead_followup"]["ai"]["enabled"] is True
    m = client.get(api("/agents/metrics")).json()["ai"]
    assert {"callsToday", "callsThisHour", "cacheHitsToday", "dailyLimit", "hourlyLimit", "agents"} <= set(m)
