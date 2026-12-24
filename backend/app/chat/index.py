"""What Chat with NADIA knows about NADIA itself: pages, buttons, API routes, tables and agents.

Two parts:

* **static** (``index_static.json``, committed): every page of the app with its purpose (hand-written ``PAGE_GUIDE``),
  its header and the buttons found in its source. The API image has no frontend source, so the file is generated in
  the repo and shipped with the backend:  ``cd backend && python -m app.chat.index --write``.
* **runtime** (built once per process, cheap): every table from the SQLAlchemy metadata with what it holds (model
  docstring), API routes, agents from the registry. Live row counts are read per workspace when asked.
"""

from __future__ import annotations

import json
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

STATIC_PATH = Path(__file__).with_name("index_static.json")

# path → (title, purpose, keywords). Purpose is written for people: what the page is for and what it answers.
PAGE_GUIDE: dict[str, tuple[str, str, str]] = {
    "/dashboard": ("Dashboard", "One view of Facebook + Instagram: reach, impressions, engagement, leads, qualified leads, ad spend, "
                   "cost per lead and followers, with a platform switch (All / Facebook / Instagram).", "dashboard home overview kpi"),
    "/campaigns": ("Campaigns", "Every campaign (organic plans and Meta ads in one flow): status, budget, lead goal, leads and spend. "
                   "Create a campaign or an ad from here.", "campaign campaigns budget goal"),
    "/campaigns/new": ("New campaign", "Step-by-step wizard to plan a new campaign: platform, goal, budget, content and ads.",
                       "new campaign create wizard"),
    "/leads": ("Leads", "All leads in one list: Instagram leads (comments, DMs, bio link), Meta lead-form leads (Facebook / "
               "Instagram) and Kiosk Application Form applicants, with source, campaign, ad and qualification. Tabs All / "
               "Facebook / Instagram / Kiosk form; every lead has an attribution chip (e.g. \"Meta ad · Instagram\", \"Meta ad · "
               "Facebook or Instagram (not recorded)\", organic) with its evidence as the tooltip, and the Facebook / Instagram / Kiosk form cards "
               "show how many leads each tab counts and how many have no recorded platform. \"Tag your Meta ads\" gives the "
               "URL parameters for Ads Manager so future leads say their platform. Names only for roles allowed to see "
               "them; phones always masked.", "lead leads applicants kiosk qualification attribution source chip facebook instagram"),
    "/comments": ("Comments", "Comments from Instagram and Facebook with sentiment and intent; reply drafts go through the "
                  "approval flow.", "comment comments reply sentiment"),
    "/facebook": ("Facebook Page", "The connected Facebook Page: followers, reach, engagement by day.", "facebook page fb"),
    "/facebook/posts": ("Facebook posts", "Every Facebook Page post with likes, comments, shares, reach.", "facebook posts fb post"),
    "/content": ("Content", "Instagram reels and posts with views, likes, comments, saves and shares.", "content reels instagram posts"),
    "/instagram/publish": ("Publish", "Schedule or publish Instagram posts and reels (needs the publish permission).",
                           "publish schedule post instagram"),
    "/audience": ("Audience", "Who follows: age, gender, cities, countries, active hours.", "audience followers demographics city"),
    "/ads": ("Ads", "Meta ads reports: spend, leads, cost per lead, CTR per campaign and ad, Facebook vs Instagram split, "
             "download leads.", "ads meta spend cpl ctr"),
    "/ads/performance": ("Ads performance", "Ad-by-ad performance table with breakdowns by platform, age, region and hour.",
                         "ad performance breakdown"),
    "/ads/experiments": ("Ad experiments", "A/B tests between ad versions and which one won.", "experiment ab test"),
    "/ads/signups": ("Website sign-ups", "Kiosk Application Form applicants matched to campaigns.", "signups kiosk form website"),
    "/ads/overview": ("Ads overview", "Account-level summary of the Meta ad accounts.", "ads overview account"),
    "/ai-insights": ("AI insights", "AI-written insights and recommended actions from your data.", "ai insights recommendation"),
    "/agents": ("Agents", "NADIA's 13 agents: turn each on or off, set limits and autonomy, see status. Includes the growth "
                "agents Comment lead catcher, Weekly content calendar and Follow-through watchdog.", "agents agent automation"),
    "/agents/inbox": ("Agents inbox", "Approval inbox: everything an agent proposes (replies, posts, budget changes, captured "
                      "leads, content plans) waits here for a person to approve, edit or reject. \"Look at these first\" "
                      "lists medium/high-risk items and those expiring within 24 h; filter by status, agent, type and risk, "
                      "search, select several to approve or reject together, keyboard shortcuts.",
                      "inbox approval approve reject proposals risk expire bulk"),
    "/agents/runs": ("Agent activity", "Every agent run with what it looked at and proposed.", "runs activity history agent"),
    "/agents/metrics": ("Agent metrics", "Acceptance rate, edits, time saved and AI usage per agent.", "metrics agent quality"),
    "/reports": ("Reports", "Weekly and monthly reports to read, download or share.", "report reports weekly monthly"),
    "/activity": ("Activity log", "Audit log: who changed what and when, including agent and chat actions.", "activity log audit"),
    "/notifications": ("Notifications", "Alerts about syncs, agents and accounts.", "notifications alerts"),
    "/settings": ("Settings", "Workspace, team and roles, integrations (Meta, Instagram, AI), brand rules.", "settings team roles integrations"),
    "/accounts": ("Accounts", "Connected Instagram and Facebook accounts and their sync state.", "accounts connect instagram facebook"),
}

ROUTE_FILES: dict[str, str] = {
    "/dashboard": "pages/DashboardPage.tsx", "/campaigns": "pages/campaigns/CampaignsPage.tsx",
    "/campaigns/new": "pages/campaigns/NewCampaignPage.tsx", "/leads": "pages/LeadsPage.tsx", "/comments": "pages/CommentsPage.tsx",
    "/facebook": "pages/facebook/FacebookPage.tsx", "/facebook/posts": "pages/facebook/FacebookPostsPage.tsx",
    "/content": "pages/content/ContentLibraryPage.tsx", "/instagram/publish": "pages/instagram/PublishPage.tsx",
    "/audience": "pages/AudiencePage.tsx", "/ads": "pages/ads/AdsDashboardPage.tsx", "/ads/performance": "pages/ads/AdsPerformancePage.tsx",
    "/ads/experiments": "pages/ads/AdsExperimentsPage.tsx", "/ads/signups": "pages/ads/AdsSignupsPage.tsx",
    "/ads/overview": "pages/ads/AdsOverviewPage.tsx", "/ai-insights": "pages/ai-insights/AiInsightsPage.tsx",
    "/agents": "pages/agents/AgentsPage.tsx", "/agents/inbox": "pages/agents/AgentsInboxPage.tsx",
    "/agents/runs": "pages/agents/AgentsRunsPage.tsx", "/agents/metrics": "pages/agents/AgentsMetricsPage.tsx",
    "/reports": "pages/reports/ReportsPage.tsx", "/activity": "pages/ActivityLogPage.tsx", "/notifications": "pages/NotificationsPage.tsx",
    "/settings": "pages/SettingsPage.tsx", "/accounts": "pages/accounts/AccountsPage.tsx",
}

# What the most-asked tables hold (overrides the model docstring, which is written for developers).
TABLE_GUIDE: dict[str, str] = {
    "ads_meta_ads": "One Meta ad: campaign, ad name, status, spend, impressions, clicks, CTR, leads, Facebook/Instagram breakdown.",
    "ads_leads": "Meta lead-form leads (private: name, phone, answers): which ad, Facebook or Instagram, qualification.",
    "ads_website_signups": "Kiosk Application Form applicants, matched to a campaign when possible (private).",
    "ads_creatives": "The caption text and picture each ad ran with.",
    "ads_studio_drafts": "Ad Studio drafts: ads being prepared before going to Meta.",
    "ads_sync_runs": "History of Meta ads and sign-up syncs.",
    "campaigns": "Campaigns: name, code, platform (Facebook / Instagram / both), status, budget, lead goal.",
    "leads": "Instagram leads: from comments, DMs, bio link or profile visits, with status and campaign.",
    "comments": "Instagram comments with sentiment and intent.",
    "facebook_posts": "Facebook Page posts with likes, comments, shares, reach and impressions.",
    "facebook_pages": "Connected Facebook Pages.",
    "instagram_media": "Instagram posts and reels with likes and comments.",
    "instagram_connections": "Connected Instagram professional accounts.",
    "agents": "NADIA's agents per workspace: on/off, autonomy, limits, schedule.",
    "agent_runs": "Every agent run: when, what it looked at, how it ended.",
    "agent_actions": "What agents proposed (replies, posts, budget changes) and whether a person approved it.",
    "agent_feedback": "Approve / edit / reject decisions used to judge agent quality.",
    "activity_events": "Audit log: who did what and when.",
    "team_members": "People in the workspace and their role (Owner, Admin, Editor, Viewer).",
    "users": "Login accounts.",
    "workspaces": "Workspaces (one per organisation).",
    "insights": "AI insights shown on the AI insights page.",
    "recommended_actions": "Recommended next steps attached to insights.",
    "notifications": "Alerts shown in the bell menu.",
    "reports": "Saved reports.",
    "chat_questions": "Chat with NADIA questions sent to Claude, with their answers (kept two days).",
    "ai_response_cache": "Cached AI answers, so the same question costs nothing twice.",
    "ai_usage_records": "Every AI provider call with tokens used.",
    "instagram_publications": "Instagram posts scheduled or published from NADIA.",
    "audience_snapshots": "Follower demographics snapshots.",
}


# =============================================================================== static (generated)
_T = r"t\(\s*'((?:[^'\\]|\\.)+)'"
_BUTTON = re.compile(r"<Button\b[^>]*>\s*\{?\s*" + _T, re.S)
_HEADER = re.compile(r"<PageHeader\b[^>]*?title=\{" + _T + r"(?:[^>]*?description=\{" + _T + r")?", re.S)
_IMPORT = re.compile(r"from '@/((?:features|pages|components/(?!ui|layout)\w+)/[\w/.-]+)'")


def _resolve(src: Path, module: str) -> Path | None:
    base = src / module
    for candidate in (base.with_suffix(".tsx"), base.with_suffix(".ts"), base / "index.tsx", base / "index.ts"):
        if candidate.is_file():
            return candidate
    return None


def _scan_page(src: Path, entry: Path, depth: int = 2) -> tuple[list[str], list[str]]:
    seen: set[Path] = set()
    headers: list[str] = []
    buttons: list[str] = []
    queue = [(entry, 0)]
    while queue:
        path, level = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        body = path.read_text(encoding="utf-8")
        for title, description in _HEADER.findall(body):
            headers.append(title + (f" — {description}" if description else ""))
        buttons += [b for b in _BUTTON.findall(body) if len(b) <= 60]
        if level < depth:
            for module in _IMPORT.findall(body):
                found = _resolve(src, module)
                if found and found.suffix == ".tsx" and not found.name.endswith(".test.tsx"):
                    queue.append((found, level + 1))
    return headers, list(dict.fromkeys(buttons))[:30]


def build_static(frontend_src: Path) -> dict[str, Any]:
    pages = []
    for path, (title, purpose, keywords) in PAGE_GUIDE.items():
        headers: list[str] = []
        buttons: list[str] = []
        rel = ROUTE_FILES.get(path)
        if rel and (frontend_src / rel).is_file():
            headers, buttons = _scan_page(frontend_src, frontend_src / rel)
        pages.append({"path": path, "title": title, "purpose": purpose, "keywords": keywords,
                      "header": headers[0] if headers else None, "buttons": buttons})
    return {"version": 1, "pages": pages}


@lru_cache(maxsize=1)
def static_index() -> dict[str, Any]:
    try:
        return json.loads(STATIC_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # fall back to the guide alone
        return {"version": 1, "pages": [{"path": p, "title": t, "purpose": u, "keywords": k, "header": None, "buttons": []}
                                        for p, (t, u, k) in PAGE_GUIDE.items()]}


# =============================================================================== runtime
@lru_cache(maxsize=1)
def tables() -> list[dict[str, str]]:
    """Every table NADIA owns, with what it holds (first sentence of the model docstring)."""
    import app.models  # noqa: F401  (registers every model)
    from app.models.base import Base

    out = []
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        table = getattr(cls, "__tablename__", None)
        if not table:
            continue
        doc = " ".join((cls.__doc__ or "").replace("``", "").replace("**", "").split())
        first = TABLE_GUIDE.get(table) or (re.split(r"(?<=\.)\s", doc, maxsplit=1)[0] if doc else table.replace("_", " ").capitalize() + ".")
        workspace = "workspace_id" in mapper.columns
        out.append({"table": table, "model": cls.__name__, "holds": first[:220], "columns": len(mapper.columns),
                    "workspace": workspace})
    return sorted(out, key=lambda r: r["table"])


def table_counts(db: Session, workspace_id: str, names: list[str]) -> dict[str, int | None]:
    """Live row counts for the workspace (raw SQL is not tenant-filtered, so workspace_id is filtered here)."""
    known = {t["table"]: t for t in tables()}
    out: dict[str, int | None] = {}
    for name in names:
        meta = known.get(name)
        if meta is None:
            continue
        if not meta["workspace"]:  # not counted: the table has no workspace column, so a count could include other tenants
            out[name] = None
            continue
        sql = f'SELECT count(*) FROM "{name}"' + (" WHERE workspace_id = :ws" if meta["workspace"] else "")
        try:
            out[name] = int(db.execute(text(sql), {"ws": workspace_id}).scalar_one())
        except Exception:  # noqa: BLE001 — a table missing on an older schema must not break the chat
            db.rollback()
            out[name] = None
    return out


@lru_cache(maxsize=1)
def api_routes() -> list[dict[str, str]]:
    from app.api.router import api_router

    out = []
    for route in api_router.routes:
        methods = sorted(m for m in getattr(route, "methods", []) or [] if m != "HEAD")
        if methods:
            out.append({"path": getattr(route, "path", ""), "methods": ",".join(methods), "name": getattr(route, "name", "")})
    return out


def agents_catalog() -> list[dict[str, Any]]:
    from app.agents.registry import AGENTS

    return [{"key": a.key, "title": a.title, "description": a.description, "implemented": bool(a.implemented),
             "trigger": getattr(a, "trigger_label", "")} for a in AGENTS.values()]


STOPWORDS = frozenset("the and for what does where which with this that from page pages tab open kholo khol dikhao show how kya hai "
                      "kahan kaise karta karti about into your our are can".split())


def find_pages(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Pages whose title, keywords, purpose or buttons match the (normalized) question best."""
    tokens = [t for t in query.split() if len(t) > 2 and t not in STOPWORDS]
    scored = []
    for page in static_index()["pages"]:
        hay_title = f"{page['title']} {page['keywords']}".lower()
        hay_rest = f"{page['purpose']} {' '.join(page['buttons'])}".lower()
        score = sum(3 for t in tokens if t in hay_title) + sum(1 for t in tokens if t in hay_rest)
        if score:
            scored.append((score, page))
    scored.sort(key=lambda s: -s[0])
    return [p for _, p in scored[:limit]]


def find_buttons(query: str, limit: int = 4) -> list[dict[str, str]]:
    """Buttons whose label appears in the question (e.g. 'what does Download all leads do')."""
    out = []
    for page in static_index()["pages"]:
        for label in page["buttons"]:
            low = label.lower()
            if len(low) > 4 and low in query:
                out.append({"label": label, "page": page["title"], "path": page["path"], "purpose": page["purpose"]})
    return out[:limit]


def _main(argv: list[str]) -> int:
    if "--write" not in argv:
        print("usage: python -m app.chat.index --write   (run from backend/, needs ../frontend/src)")
        return 2
    src = Path(__file__).resolve().parents[3] / "frontend" / "src"
    if not src.is_dir():
        print(f"frontend source not found at {src}")
        return 1
    data = build_static(src)
    STATIC_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {STATIC_PATH.name}: {len(data['pages'])} pages, {sum(len(p['buttons']) for p in data['pages'])} buttons")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
