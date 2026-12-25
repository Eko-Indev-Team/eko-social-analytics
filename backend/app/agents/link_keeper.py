"""``link_keeper`` — Link Keeper (docs/AGENTS_PLAN.md §2b, phase 3). No AI. It reads; it never edits.

It checks the apply links in NADIA's own outputs: other agents' actions (payloads and results of the last 7 days: posts,
scheduled posts, replies and messages, tasks), Ad Studio drafts (destination URL + the ad's ``url_tags``), scheduled
Instagram and Facebook posts and the DM replies NADIA sent. Two checks, both from its own knowledge base:

* **tracked** — an apply link (host in ``rule.apply_hosts``) carries the UTM parameters of ``rule.utm`` (for an ad, Meta
  adds ``url_tags`` to the destination, so the two are checked together);
* **working** — a HEAD request (GET when HEAD is refused) with a short timeout to the apply hosts only, at most
  ``threshold.http_check.maxChecksPerRun`` URLs a run. Any other host is never requested.

A problem becomes an alert that names the agent (or "a person") that used the link: ``notify`` for an untracked link,
``create_task`` for a broken one. The owner of the content fixes it; Link Keeper changes nothing.

Tests replace ``HTTP_TRANSPORT`` (an ``httpx.MockTransport``); in the test environment without it no request is made.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import select

from app.models import AdsStudioDraft, AgentAction, DirectMessage, FacebookPost, InstagramPublication

from .base import Agent, AgentContext, ProposedAction

HTTP_TRANSPORT: httpx.BaseTransport | None = None  # tests: httpx.MockTransport
DEFAULT_HOSTS: dict[str, Any] = {"hosts": ["kiosk.eko.in"]}
DEFAULT_UTM: dict[str, Any] = {"required": ["utm_source", "utm_medium", "utm_campaign"]}
DEFAULT_HTTP: dict[str, Any] = {"timeoutSeconds": 5, "maxChecksPerRun": 20}
LOOKBACK_DAYS = 7
URL_RE = re.compile(r"https?://[^\s\"'<>()\]]+", re.IGNORECASE)
SCANNED = ("proposed", "approved", "modified", "executing", "done")
PERSON = "a person"


def _ev(label: str, value: Any, source: str) -> dict[str, Any]:
    return {"label": label, "value": value, "source": source}


def urls_in(value: Any, out: set[str] | None = None) -> set[str]:
    """Every http(s) URL in a JSON-like value (strings, lists, dicts), trailing punctuation removed."""
    out = set() if out is None else out
    if isinstance(value, str):
        for m in URL_RE.findall(value):
            out.add(m.rstrip(".,;:!?"))
    elif isinstance(value, dict):
        for v in value.values():
            urls_in(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            urls_in(v, out)
    return out


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def is_apply(url: str, hosts: list[str]) -> bool:
    host = host_of(url)
    return any(host == h or host.endswith("." + h) for h in hosts)


def missing_utm(url: str, extra_tags: str | None, required: list[str]) -> list[str]:
    params = {k for k in parse_qs(urlsplit(url).query, keep_blank_values=True)}
    if extra_tags:
        params |= {k for k in parse_qs(extra_tags, keep_blank_values=True)}
    return [p for p in required if p not in params]


def check_url(url: str, timeout: float, hosts: list[str] | None = None) -> tuple[bool, str]:
    """(works, detail). HEAD first; GET when the server refuses HEAD. Redirects are followed only while they stay on
    the apply hosts (``hosts``; the link's own host when none are given): a redirect to any other host counts as
    working and is never requested."""
    allowed = list(hosts or []) or [(urlsplit(url).hostname or "").lower()]
    try:
        with httpx.Client(transport=HTTP_TRANSPORT, timeout=timeout, follow_redirects=False) as client:
            for _ in range(5):
                resp = client.head(url)
                if resp.status_code in (403, 405, 501):
                    resp = client.get(url)
                location = resp.headers.get("location") if resp.is_redirect else None
                if not location:
                    return resp.status_code < 400, f"HTTP {resp.status_code}"
                url = str(resp.url.join(location))
                if not is_apply(url, allowed):
                    return True, f"HTTP {resp.status_code} to {urlsplit(url).hostname or 'another site'} (not requested)"
        return False, "too many redirects"
    except httpx.HTTPError as exc:
        return False, type(exc).__name__


class LinkKeeper(Agent):
    key = "link_keeper"
    title = "Link Keeper"
    description = ("Checks the apply links in NADIA's posts, ads, replies and messages: tracked (UTM tags from its knowledge base) "
                   "and working (a quick request to the apply site only). Alerts name the agent that used the link; it never "
                   "edits anything.")
    required_sources = ()
    optional_sources = ()
    tools = ("notify", "create_task")  # alerts only (shared tools); it never edits
    default_schedule = "daily 09:00"
    default_limits = {"max_actions_per_run": 10, "daily_action_cap": 20, "dedupe_hours": 168, "action_ttl_hours": 168}
    default_settings: dict[str, Any] = {}
    implemented = True
    trigger_label = "Daily 09:00 IST + manual"
    minutes_saved_per_action = 10.0

    def knowledge_seed(self, saved_settings: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {"kind": "rule", "key": "rule.apply_hosts", "body": dict(DEFAULT_HOSTS), "note": "The apply sites; only these are checked and requested."},
            {"kind": "rule", "key": "rule.utm", "body": dict(DEFAULT_UTM), "note": "UTM parameters every apply link must carry."},
            {"kind": "threshold", "key": "threshold.http_check", "body": dict(DEFAULT_HTTP), "note": "Timeout (seconds) and requests per run."},
        ]

    def collect(self, ctx: AgentContext) -> dict[str, Any]:
        db, now = ctx.db, ctx.now
        kb = ctx.knowledge
        hosts = [str(h).lower() for h in ((kb.body("rule.apply_hosts", {}) if kb else {}) or DEFAULT_HOSTS).get("hosts") or [] if str(h).strip()]
        required = [str(p) for p in ((kb.body("rule.utm", {}) if kb else {}) or DEFAULT_UTM).get("required") or []]
        http = {**DEFAULT_HTTP, **((kb.body("threshold.http_check", {}) if kb else {}) or {})}
        since = now - timedelta(days=LOOKBACK_DAYS)
        uses: dict[tuple[str, str], dict[str, Any]] = {}  # (url, used by) → {where, tags}

        def use(url: str, by: str, where: str, tags: str | None = None) -> None:
            if is_apply(url, hosts):
                uses.setdefault((url, by), {"url": url, "usedBy": by, "where": where, "tags": tags})

        for a in db.scalars(select(AgentAction).where(AgentAction.created_at >= since, AgentAction.status.in_(SCANNED),
                                                      AgentAction.agent_key != self.key).order_by(AgentAction.created_at)):
            for url in urls_in([a.final_payload or a.payload or {}, a.result or {}]):
                use(url, a.agent_key, f"{a.kind} action")
        planner = {str((a.result or {}).get("draftId")): a.agent_key for a in db.scalars(select(AgentAction).where(
            AgentAction.agent_key == "campaign_planner", AgentAction.kind == "create_campaign_draft", AgentAction.created_at >= now - timedelta(days=30)))}
        for d in db.scalars(select(AdsStudioDraft).where(AdsStudioDraft.created_at >= now - timedelta(days=30))):
            dest = (d.brief or {}).get("destination") or {}
            url = dest.get("url") if dest.get("type", "website") == "website" else None
            if isinstance(url, str) and url:
                use(url, planner.get(d.id, PERSON), f"Ad Studio draft {d.id}", ((d.payload or {}).get("ad") or {}).get("url_tags"))
        for p in db.scalars(select(InstagramPublication).where(InstagramPublication.status.in_(("scheduled", "queued")))):
            for url in urls_in(p.caption):
                use(url, PERSON, "scheduled Instagram post")
        for p in db.scalars(select(FacebookPost).where(FacebookPost.status == "scheduled")):
            for url in urls_in([p.message, p.link_url]):
                use(url, PERSON, "scheduled Facebook post")
        for m in db.scalars(select(DirectMessage).where(DirectMessage.direction == "out", DirectMessage.sent_at >= since)):
            for url in urls_in(m.text):
                use(url, "dm_responder", "sent DM reply")
        # A scheduled post an agent proposed is the agent's, not "a person's".
        agent_urls = {u for (u, by) in uses if by != PERSON}
        links = [v for (u, by), v in uses.items() if not (by == PERSON and u in agent_urls)]

        for link in links:
            link["missingUtm"] = missing_utm(link["url"], link.get("tags"), required)
        results: dict[str, dict[str, Any]] = {}
        skipped = 0
        can_request = HTTP_TRANSPORT is not None or getattr(ctx.settings, "app_env", "") != "test"
        for url in sorted({l["url"] for l in links}):
            if not can_request or len(results) >= int(http.get("maxChecksPerRun") or 20):
                skipped += 1
                continue
            ok, detail = check_url(url, float(http.get("timeoutSeconds") or 5), hosts)
            results[url] = {"works": ok, "detail": detail}
        for link in links:
            link["check"] = results.get(link["url"])
        notes = [f"{len(links)} apply link use(s) found in NADIA's outputs of the last {LOOKBACK_DAYS} days."]
        if skipped:
            notes.append(f"{skipped} link(s) not requested this run (per-run cap or test environment).")
        return {"observedAt": now.isoformat(), "hosts": hosts, "requiredUtm": required, "links": links, "notes": notes}

    def plan(self, ctx: AgentContext | None, snapshot: dict[str, Any]) -> list[ProposedAction]:
        from .registry import get_agent

        def title_of(key: str) -> str:
            if key == PERSON:
                return PERSON
            try:
                return get_agent(key).title
            except Exception:  # noqa: BLE001 — an unknown key is shown as is
                return key

        out: list[ProposedAction] = []
        for link in snapshot.get("links") or []:
            url, by = link["url"], link["usedBy"]
            digest = hashlib.sha1(url.encode()).hexdigest()[:12]
            who = title_of(by)
            evidence = [_ev("Link", url, link.get("where") or ""), _ev("Used by", who, "agent_actions / content")]
            check = link.get("check") or {}
            if check and not check.get("works"):
                out.append(ProposedAction(
                    kind="create_task", fingerprint=f"link_broken:{by}:{digest}", risk="low", confidence=0.85,
                    target_type="link", target_id=digest,
                    rationale=f"The apply link used by {who} ({link.get('where')}) does not work: {check.get('detail')}.",
                    evidence=[*evidence, _ev("Check", check.get("detail"), "HEAD/GET request")],
                    payload={"title": f"Broken apply link used by {who}", "href": "/agents", "category": "content", "agentTitle": self.title,
                             "body": (f"{url} answered {check.get('detail')} when Link Keeper checked it. It is used by {who} "
                                      f"({link.get('where')}). Fix the link where {who} keeps it; Link Keeper does not edit it.")},
                ))
                continue
            if link.get("missingUtm"):
                missing = ", ".join(link["missingUtm"])
                out.append(ProposedAction(
                    kind="notify", fingerprint=f"link_untracked:{by}:{digest}", risk="low", confidence=0.8,
                    target_type="link", target_id=digest,
                    rationale=f"The apply link used by {who} ({link.get('where')}) has no {missing}, so its signups cannot be traced.",
                    evidence=[*evidence, _ev("Missing UTM", missing, "link_keeper knowledge rule.utm")],
                    payload={"title": f"Untracked apply link used by {who}", "severity": "standard", "category": "account",
                             "href": "/agents", "agentTitle": self.title,
                             "body": (f"{url} ({link.get('where')}) is missing {missing}. Signups from it cannot be tied to {who}'s work. "
                                      f"Add the tags where {who} keeps the link; Link Keeper does not edit it."),
                             "meta": [{"label": "Used by", "value": who}, {"label": "Missing", "value": missing}]},
                ))
        return out

    def golden_cases(self) -> list[dict[str, Any]]:
        tracked = {"url": "https://kiosk.eko.in/signup?utm_source=ig&utm_medium=dm&utm_campaign=x", "usedBy": "dm_responder",
                   "where": "sent DM reply", "missingUtm": [], "check": {"works": True, "detail": "HTTP 200"}}
        return [
            {"name": "tracked and working links raise nothing", "input": {"links": [tracked]}, "expected": {"maxActions": 0}},
            {"name": "an untracked link names the agent that used it",
             "input": {"links": [{**tracked, "url": "https://kiosk.eko.in", "usedBy": "lead_catcher", "missingUtm": ["utm_source"]}]},
             "expected": {"kinds": ["notify"], "maxActions": 1}},
            {"name": "a broken link becomes a task",
             "input": {"links": [{**tracked, "check": {"works": False, "detail": "HTTP 404"}}]},
             "expected": {"kinds": ["create_task"], "maxActions": 1}},
        ]
