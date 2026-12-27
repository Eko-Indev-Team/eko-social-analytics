"""``compliance_guard``: the rules engine, the inline runner gate (block → failed with findings, warn → evidence), the
check/rules API, the nightly sweep (drafts, scheduled posts, pending agent actions), its tools and workspace rules."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import runner, tools_engagement
from app.agents.compliance_guard import ComplianceGuard
from app.agents.compliance_rules import check_content, effective_rules, summarize
from app.core.tenancy import bind_workspace
from app.models import AdsStudioDraft, AgentAction, FacebookComment, FacebookPost, Notification
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api, make_settings
from .test_agents_engagement import CALLS, FakeClient, _enable, _fb, _fb_comment, _run
from .test_agents_engagement import settings as settings  # noqa: F401  (fixture)


def ids(findings):
    return {f["ruleId"] for f in findings}


@pytest.fixture(autouse=True)
def fake_clients(monkeypatch):
    CALLS.clear()
    monkeypatch.setitem(tools_engagement.CLIENT_FACTORIES, "instagram", FakeClient)
    monkeypatch.setitem(tools_engagement.CLIENT_FACTORIES, "facebook", FakeClient)


@pytest.fixture
def ws(db_session: Session):
    bind_workspace(db_session, DEV_WORKSPACE)
    return db_session


# ------------------------------------------------------------------------------------------------ rules
@pytest.mark.parametrize("text,rule,severity", [
    ("Guaranteed income every month", "claim_guaranteed_income", "block"),
    ("पक्की कमाई की गारंटी", "claim_guaranteed_income", "block"),
    ("100% guaranteed returns", "claim_100_guaranteed", "block"),
    ("Start today, no risk at all", "claim_no_risk", "block"),
    ("Sarkari naukri jaisa kaam", "claim_government_job", "block"),
    ("Last chance! Apply now", "fake_urgency", "warn"),
    ("We are SBI and we are hiring", "brand_sbi_impersonation", "block"),
    ("Open an ESAF Bank account", "brand_esaf_name", "warn"),
    ("Are you unemployed? Join us", "meta_personal_attributes", "block"),
    ("Kya aap berozgar hain?", "meta_personal_attributes", "block"),
    ("Call 98765 43210 for details", "pii_phone", "block"),
    ("My Aadhaar is 2345 6789 0123", "pii_aadhaar", "block"),
    ("APPLY NOW FOR THE BEST OFFER TODAY", "style_all_caps", "warn"),
    ("Apply now!!!", "style_punctuation", "warn"),
])
def test_rules_find_problems(text, rule, severity):
    findings = check_content(text, {"channel": "public_reply"})
    found = {f["ruleId"]: f for f in findings}
    assert rule in found, findings
    assert found[rule]["severity"] == severity


def test_clean_text_and_pii_masking():
    assert check_content("Become an SBI CSP with Eko and earn a commission on each transaction.", {"channel": "ad"}) == []
    phone = next(f for f in check_content("call +91 98765 43210", {}) if f["ruleId"] == "pii_phone")
    assert "98765" not in phone["match"] and "43210" not in phone["match"]


def test_channel_and_language_rules():
    assert "brand_sbi_csp_wording" in ids(check_content("Join SBI today", {"channel": "ad"}))
    assert "brand_sbi_csp_wording" not in ids(check_content("Join SBI today", {"channel": "public_reply"}))
    assert "pii_phone" not in ids(check_content("call 98765 43210", {"channel": "email"}))
    assert "language_mismatch" in ids(check_content("Please fill the form", {"audienceLanguage": "hi"}))
    assert "language_mismatch" not in ids(check_content("Form bharein, details milegi", {"audienceLanguage": "hi"}))  # Hinglish is fine
    assert "language_mismatch" in ids(check_content("फॉर्म भरें", {"audienceLanguage": "english"}))


def test_workspace_edits_and_custom_rules():
    rules = effective_rules([{"id": "fake_urgency", "severity": "block"}, {"id": "claim_no_risk", "enabled": False},
                             {"id": "custom_loan", "label": "Loan promise", "severity": "block", "phrases": ["loan milega"], "type": "regex"}])
    by_id = {r["id"]: r for r in rules}
    assert by_id["fake_urgency"]["severity"] == "block" and by_id["claim_no_risk"]["enabled"] is False
    assert by_id["custom_loan"]["type"] == "phrases"  # custom rules are never regex
    findings = check_content("Last chance, no risk, loan milega", {}, rules)
    assert {"fake_urgency", "custom_loan"} <= ids(findings) and "claim_no_risk" not in ids(findings)
    assert summarize(findings)["blocked"]


# ------------------------------------------------------------------------------------------- runner gate
def _reply_action(ws, message: str, aid: str) -> AgentAction:
    action = AgentAction(id=aid, workspace_id=DEV_WORKSPACE, agent_key="engagement_responder", kind="reply_facebook_comment",
                         payload={"commentId": "fbcm_g1", "message": message, "audienceLanguage": "en"}, rationale="t", evidence=[], risk="medium",
                         status="approved", requires_approval=True, autonomy_level=1, target_type="facebook_comment", target_id="fbcm_g1")
    ws.add(action)
    ws.flush()
    return action


def test_block_finding_stops_the_action(ws, settings):
    _enable(ws)
    _fb(ws)
    _fb_comment(ws, "fbcm_g1", "How do I apply?")
    action = _reply_action(ws, "Call us on 98765 43210, guaranteed income!", "aga_cg_block")
    done = runner.execute_action(ws, settings, action.id)
    assert done.status == "failed" and "compliance guard" in done.result["error"]
    assert {"pii_phone", "claim_guaranteed_income"} <= ids(done.result["compliance"])
    assert CALLS == []  # nothing was posted
    assert not ws.get(FacebookComment, "fbcm_g1").replied_by_page


def test_warning_is_attached_and_the_action_runs(live_dev_workspace, ws, settings):  # executes a real (mocked) reply: live workspace (DEMO-2)
    _enable(ws)
    _fb(ws)
    _fb_comment(ws, "fbcm_g1", "How do I apply?")
    action = _reply_action(ws, "Thanks!!! Please fill the form in our bio.", "aga_cg_warn")
    done = runner.execute_action(ws, settings, action.id)
    assert done.status == "done", done.result
    assert any(e.get("ruleId") == "style_punctuation" and e["source"] == "compliance_guard" for e in done.evidence)


def test_proposals_carry_findings_in_evidence(ws, settings):
    _enable(ws, templates={"location": {"en": "Guaranteed income in your area {name}!"}})
    _fb(ws)
    _fb_comment(ws, "fbcm_g2", "Is this available in my district?")
    _run_, actions = _run(ws, settings)
    reply = actions["reply:facebook:fbcm_g2"]
    assert any(e["label"].startswith("Compliance BLOCK") and e["ruleId"] == "claim_guaranteed_income" for e in reply.evidence)


def test_workspace_rule_edit_applies_inline(ws, settings):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)["compliance_guard"]
    row.settings = {"rules": [{"id": "style_punctuation", "severity": "block"}]}
    _enable(ws)
    _fb(ws)
    _fb_comment(ws, "fbcm_g1", "How do I apply?")
    action = _reply_action(ws, "Thanks!!! See the link in our bio.", "aga_cg_ws")
    assert runner.execute_action(ws, settings, action.id).status == "failed"


# --------------------------------------------------------------------------------------------------- API
def test_check_and_rules_api(client, viewer_client):
    r = viewer_client.post(api("/agents/compliance/check"), json={"text": "100% guaranteed income, no risk!", "channel": "ad", "audienceLanguage": "en"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["blocked"] is True and body["blocks"] >= 2
    assert {"claim_100_guaranteed", "claim_no_risk"} <= ids(body["findings"])
    assert client.post(api("/agents/compliance/check"), json={"text": "x", "channel": "fax"}).status_code == 422
    rules = client.get(api("/agents/compliance/rules")).json()
    assert {r["id"] for r in rules["rules"]} >= set(rules["defaultIds"])


def test_compliance_guard_can_be_enabled(client_as):
    admin = client_as("usr-rahul")
    r = admin.patch(api("/agents/compliance_guard"), json={"enabled": True})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True
    r = admin.patch(api("/agents/engagement_responder"), json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True


# ------------------------------------------------------------------------------------------------ sweep
def _enable_guard(ws, autonomy: int = 1):
    row = runner.ensure_agents(ws, DEV_WORKSPACE)["compliance_guard"]
    row.enabled, row.autonomy_level = True, autonomy
    ws.flush()


def _sweep(ws, settings):
    run = runner.run_agent(ws, settings, DEV_WORKSPACE, "compliance_guard")
    assert run.status == "succeeded", run.error
    return run, list(ws.scalars(select(AgentAction).where(AgentAction.run_id == run.id)))


def test_sweep_with_nothing_to_check(ws, settings):
    _enable_guard(ws)
    run, actions = _sweep(ws, settings)
    assert actions == [] and run.context_snapshot["notes"]


def test_sweep_flags_drafts_posts_and_pending_actions(ws, settings):
    _enable_guard(ws, autonomy=2)
    ws.add(AdsStudioDraft(id="asd_cg1", workspace_id=DEV_WORKSPACE, platform="both", brief={"language": "english"},
                          copy={"headline_line1": "Guaranteed income", "primary_text": "Become an SBI CSP with Eko."}, status="draft"))
    _fb(ws)
    ws.add(FacebookPost(id="fbpo_cg2", workspace_id=DEV_WORKSPACE, page_id="fbpg_e1", fb_post_id="7001_2", status="scheduled",
                        message="Sarkari naukri! Apply now!!!", scheduled_publish_time=utcnow() + timedelta(days=1)))
    ws.add(FacebookPost(id="fbpo_cg3", workspace_id=DEV_WORKSPACE, page_id="fbpg_e1", fb_post_id="7001_3", status="scheduled",
                        message="Become an SBI CSP with Eko.", scheduled_publish_time=utcnow() + timedelta(days=1)))
    _fb_comment(ws, "fbcm_g3", "Kab milega?")
    pending = AgentAction(id="aga_cg_pending", workspace_id=DEV_WORKSPACE, agent_key="engagement_responder", kind="reply_facebook_comment",
                          payload={"commentId": "fbcm_g3", "message": "Call 98765 43210"}, rationale="t", evidence=[], risk="medium", status="proposed",
                          requires_approval=True, autonomy_level=1, target_type="facebook_comment", target_id="fbcm_g3")
    ws.add(pending)
    ws.flush()
    run, actions = _sweep(ws, settings)
    by_target = {(a.kind, a.target_id): a for a in actions}
    assert ("flag_content", "asd_cg1") in by_target and ("flag_content", "fbpo_cg2") in by_target
    assert ("flag_content", "fbpo_cg3") not in by_target  # clean
    flag = by_target[("flag_content", "fbpo_cg2")]
    assert flag.status == "done" and {"claim_government_job", "style_punctuation"} <= {f["ruleId"] for f in flag.payload["findings"]}
    assert ws.get(Notification, flag.result["notificationId"]).category == "content"
    block = by_target[("block_action", "aga_cg_pending")]
    assert block.status == "done"
    ws.refresh(pending)
    assert pending.status == "rejected" and pending.result["reason"] == "Blocked by the compliance guard"
    from app.agents.compliance_guard import block_undo
    block_undo(runner.tool_context(ws, settings, block, member_id=None, now=utcnow()), block.payload, block.undo)
    ws.refresh(pending)
    assert pending.status == "proposed"
    # Same content, same fingerprint → not raised again.
    _run2, again = _sweep(ws, settings)
    assert not any(a.target_id in ("asd_cg1", "fbpo_cg2") for a in again)


def test_flag_dry_run(ws, settings):
    from app.agents.compliance_guard import flag_dry_run

    action = AgentAction(id="aga_cg_dry", workspace_id=DEV_WORKSPACE, agent_key="compliance_guard", kind="flag_content", payload={},
                         rationale="t", evidence=[], risk="low", status="proposed", requires_approval=True, autonomy_level=1)
    ctx = runner.tool_context(ws, settings, action, member_id=None, now=utcnow())
    before = ws.scalar(select(func.count()).select_from(Notification))
    assert flag_dry_run(ctx, {"title": "t", "body": "b", "findings": [{}]})["findings"] == 1
    assert ws.scalar(select(func.count()).select_from(Notification)) == before


def test_golden_cases_pass():
    agent = ComplianceGuard()
    for case in agent.golden_cases():
        fps = [a.fingerprint for a in agent.plan(None, case["input"])]
        expected = case["expected"]
        if "maxActions" in expected:
            assert len(fps) <= expected["maxActions"], case["name"]
        for fp in expected.get("fingerprints", []):
            assert fp in fps, case["name"]
