"""Every agent's own knowledge base (docs/AGENTS_PLAN.md §2b (d), phase 2).

One agent, one knowledge base: the rules, templates, FAQ answers, playbooks and examples an agent works from are rows
of ``agent_knowledge`` owned by that agent (``owner_agent_key``). Nothing else reads or changes them:

* agents read through ``ctx.knowledge`` (``Knowledge``), bound to their own key. It lists and gets the agent's own
  **active** entries only, and records every entry it hands out as ``{id, key, version}``; the runner stores that list
  on the run (``agent_runs.context_snapshot.kb``) and on each action's evidence ("Knowledge used"). Asking it for
  another agent's entries raises ``KnowledgeOwnershipError``;
* the code defaults are each agent's ``knowledge_seed(saved_settings)``. They are added lazily and idempotently per
  workspace (``ensure_seeded``: source=seed, active, version 1, only keys the workspace has never had), so day one
  behaves exactly as before. A seed takes the value the agent used until now (a saved settings override, else the
  code default);
* without a database (golden cases, unit tests) ``Knowledge.from_seed`` serves the same seed entries from memory;
* an agent changes its own knowledge only by proposing ``propose_kb_change``. That tool ALWAYS waits for a person
  (``requires_approval``), at every autonomy level. Approving it activates the new version and retires the old one;
  Undo re-activates the previous version. People edit, retire and restore entries on the agent's panel
  (``/agents/{key}/knowledge``); every change is a new version, nothing is overwritten.

Settings keep how an agent runs (on/off, autonomy, schedule, limits, recipients, toggles and the numeric thresholds of
its settings panel). The knowledge base keeps what it knows. Each item lives in one place.
"""

from __future__ import annotations

import copy
import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import AgentKnowledge
from app.models.agents import KNOWLEDGE_KINDS, KNOWLEDGE_SOURCES
from app.services.common import utcnow

from .tools import Tool, ToolError, agent_key_of, register

if TYPE_CHECKING:  # pragma: no cover
    from .base import Agent, AgentContext

KB_TOOL = "propose_kb_change"
KB_PREFIX = "akb_"
KB_OPS = ("add", "change", "retire")
MAX_KEY = 120
MAX_BODY_CHARS = 20_000


class KnowledgeOwnershipError(PermissionError):
    """An agent (or a request on its behalf) reached for another agent's knowledge."""


def new_kb_id() -> str:
    return f"{KB_PREFIX}{secrets.token_hex(8)}"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# ------------------------------------------------------------------------------------------------- seeds
def seed_for(agent: Agent, row_settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The agent's seed entries ``[{kind, key, body}]`` in seed order (invalid or repeated keys dropped)."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in agent.knowledge_seed(dict(row_settings or {})) or []:
        key = str(item.get("key") or "").strip()[:MAX_KEY]
        kind = item.get("kind")
        body = item.get("body")
        if not key or key in seen or kind not in KNOWLEDGE_KINDS or not isinstance(body, dict):
            continue
        seen.add(key)
        out.append({"kind": kind, "key": key, "body": copy.deepcopy(body)})
    return out


def seed_order(agent: Agent) -> dict[str, int]:
    return {e["key"]: i for i, e in enumerate(seed_for(agent, {}))}


def ensure_seeded(db: Session, workspace_id: str, agent: Agent, row_settings: dict[str, Any] | None = None) -> int:
    """Add the agent's seed entries the workspace has never had (any status). Never overwrites manual or learned
    versions, never re-adds a retired key. Idempotent and race-safe. Returns how many entries were added."""
    if not seed_for(agent, row_settings):
        return 0
    existing = set(db.scalars(select(AgentKnowledge.key).where(AgentKnowledge.workspace_id == workspace_id,
                                                               AgentKnowledge.owner_agent_key == agent.key)))
    if all(e["key"] in existing for e in seed_for(agent, row_settings)):
        return 0
    # Only now (something to add): an agent that took a job over may start from the old owner's saved values (one-time copy).
    entries = seed_for(agent, agent.seed_inputs(db, workspace_id, dict(row_settings or {})))
    missing = [e for e in entries if e["key"] not in existing]
    if not missing:
        return 0
    if not missing:
        return 0
    now = utcnow()
    db.execute(pg_insert(AgentKnowledge).values([{
        "id": new_kb_id(), "workspace_id": workspace_id, "owner_agent_key": agent.key, "kind": e["kind"], "key": e["key"],
        "body": e["body"], "version": 1, "status": "active", "source": "seed", "approved_at": now,
    } for e in missing]).on_conflict_do_nothing())
    return len(missing)


# ------------------------------------------------------------------------------------------- the handle
def _entry(row: AgentKnowledge) -> dict[str, Any]:
    return {"id": row.id, "kind": row.kind, "key": row.key, "body": row.body or {}, "version": row.version, "status": row.status,
            "source": row.source, "createdAt": row.created_at}


class Knowledge:
    """Read-only view of ONE agent's active knowledge. Every entry handed out is recorded in ``used``."""

    def __init__(self, owner: str, entries: list[dict[str, Any]], order: dict[str, int] | None = None) -> None:
        self.owner = owner
        order = order or {}
        self._entries = sorted(entries, key=lambda e: (order.get(e["key"], len(order)), str(e.get("createdAt") or ""), e["key"]))
        self._by_key = {e["key"]: e for e in self._entries}
        self.used: list[dict[str, Any]] = []
        self._seen: set[str] = set()

    @classmethod
    def from_seed(cls, agent: Agent, row_settings: dict[str, Any] | None = None) -> Knowledge:
        entries = [{"id": f"seed:{e['key']}", **e, "version": 1, "status": "active", "source": "seed"} for e in seed_for(agent, row_settings)]
        return cls(agent.key, entries, seed_order(agent))

    @classmethod
    def load(cls, db: Session, workspace_id: str, agent: Agent) -> Knowledge:
        rows = db.scalars(select(AgentKnowledge).where(AgentKnowledge.workspace_id == workspace_id, AgentKnowledge.owner_agent_key == agent.key,
                                                      AgentKnowledge.status == "active"))
        return cls(agent.key, [_entry(r) for r in rows], seed_order(agent))

    # ------------------------------------------------------------------------------------------- reads
    def _guard(self, owner: str | None) -> None:
        if owner is not None and owner != self.owner:
            raise KnowledgeOwnershipError(f"{self.owner} cannot read the knowledge of {owner}: each agent reads only its own.")

    def _use(self, entry: dict[str, Any]) -> None:
        if entry["id"] not in self._seen:
            self._seen.add(entry["id"])
            self.used.append({"id": entry["id"], "key": entry["key"], "version": entry["version"]})

    def entries(self, kind: str | None = None, *, prefix: str | None = None, owner: str | None = None) -> list[dict[str, Any]]:
        self._guard(owner)
        out = [e for e in self._entries if (kind is None or e["kind"] == kind) and (prefix is None or e["key"].startswith(prefix))]
        for e in out:
            self._use(e)
        return [copy.deepcopy(e) for e in out]

    def get(self, key: str, *, owner: str | None = None) -> dict[str, Any] | None:
        self._guard(owner)
        entry = self._by_key.get(key)
        if entry is None:
            return None
        self._use(entry)
        return copy.deepcopy(entry)

    def body(self, key: str, default: Any = None, *, owner: str | None = None) -> Any:
        entry = self.get(key, owner=owner)
        return entry["body"] if entry is not None else copy.deepcopy(default)

    def bodies(self, prefix: str, *, owner: str | None = None) -> dict[str, dict[str, Any]]:
        """{key without the prefix: body} of the active entries whose key starts with ``prefix``, in seed order."""
        return {e["key"][len(prefix):]: e["body"] for e in self.entries(prefix=prefix, owner=owner)}

    @property
    def keys(self) -> list[str]:
        return [e["key"] for e in self._entries]


def for_agent(ctx: AgentContext | None, agent: Agent) -> Knowledge:
    """The agent's own knowledge: ``ctx.knowledge`` when the runner bound it, else loaded (and seeded) from the
    database, else the in-memory seed (no database: golden cases, unit tests)."""
    if ctx is not None and getattr(ctx, "knowledge", None) is not None:
        if ctx.knowledge.owner != agent.key:
            raise KnowledgeOwnershipError(f"{agent.key} was handed the knowledge of {ctx.knowledge.owner}.")
        return ctx.knowledge
    row_settings = getattr(getattr(ctx, "agent", None), "settings", None) if ctx is not None else None
    db = getattr(ctx, "db", None) if ctx is not None else None
    if isinstance(db, Session) and ctx.workspace_id:
        ensure_seeded(db, ctx.workspace_id, agent, row_settings)
        kb = Knowledge.load(db, ctx.workspace_id, agent)
    else:
        kb = Knowledge.from_seed(agent, row_settings)
    if ctx is not None:
        ctx.knowledge = kb
    return kb


def used_evidence(kb: Knowledge | None) -> dict[str, Any] | None:
    """The "Knowledge used" evidence row of an action (None when the run read no entry)."""
    if kb is None or not kb.used:
        return None
    return {"label": "Knowledge used", "value": ", ".join(f"{u['key']} v{u['version']}" for u in kb.used[:12])
            + (f" (+{len(kb.used) - 12} more)" if len(kb.used) > 12 else ""),
            "source": f"agent_knowledge · {kb.owner}", "kb": list(kb.used)}


# ------------------------------------------------------------------------------------------ versions (DB)
def _owned(db: Session, workspace_id: str, owner: str):
    return select(AgentKnowledge).where(AgentKnowledge.workspace_id == workspace_id, AgentKnowledge.owner_agent_key == owner)


def active_row(db: Session, workspace_id: str, owner: str, key: str) -> AgentKnowledge | None:
    return db.scalar(_owned(db, workspace_id, owner).where(AgentKnowledge.key == key, AgentKnowledge.status == "active"))


def owned_row(db: Session, workspace_id: str, owner: str, entry_id: str) -> AgentKnowledge | None:
    """The entry ``entry_id`` when it belongs to ``owner``; raises ``KnowledgeOwnershipError`` when it is another agent's."""
    row = db.scalar(select(AgentKnowledge).where(AgentKnowledge.workspace_id == workspace_id, AgentKnowledge.id == entry_id))
    if row is not None and row.owner_agent_key != owner:
        raise KnowledgeOwnershipError(f"Entry {entry_id} belongs to {row.owner_agent_key}, not {owner}.")
    return row


def validate_body(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or not body:
        raise ValueError("The entry needs a body (a JSON object with at least one field).")
    import json

    if len(json.dumps(body, ensure_ascii=False)) > MAX_BODY_CHARS:
        raise ValueError(f"The entry is longer than {MAX_BODY_CHARS:,} characters.")
    return body


def new_version(db: Session, workspace_id: str, owner: str, key: str, *, body: dict[str, Any], source: str, kind: str | None = None,
                created_by: str | None = None, approved_by: str | None = None, note: str | None = None,
                action_id: str | None = None) -> tuple[AgentKnowledge, AgentKnowledge | None]:
    """Write a new active version of ``owner``'s entry ``key`` and retire the active one. Returns (new, previous)."""
    if source not in KNOWLEDGE_SOURCES:
        raise ValueError(f"Unknown source {source!r}.")
    key = str(key or "").strip()[:MAX_KEY]
    if not key:
        raise ValueError("The entry needs a key.")
    body = validate_body(body)
    previous = active_row(db, workspace_id, owner, key)
    kind = kind or (previous.kind if previous is not None else None)
    if kind not in KNOWLEDGE_KINDS:
        raise ValueError("The entry needs a kind: " + ", ".join(KNOWLEDGE_KINDS) + ".")
    top = db.scalar(select(func.max(AgentKnowledge.version)).where(AgentKnowledge.workspace_id == workspace_id,
                                                                    AgentKnowledge.owner_agent_key == owner, AgentKnowledge.key == key)) or 0
    now = utcnow()
    if previous is not None:
        previous.status = "retired"
        db.flush()
    row = AgentKnowledge(id=new_kb_id(), workspace_id=workspace_id, owner_agent_key=owner, kind=kind, key=key, body=body, version=top + 1,
                         status="active", source=source, note=(note or None) and str(note)[:1000], action_id=action_id,
                         created_by=created_by, approved_by=approved_by, approved_at=now)
    db.add(row)
    db.flush()
    return row, previous


def retire(db: Session, workspace_id: str, owner: str, key: str) -> AgentKnowledge | None:
    row = active_row(db, workspace_id, owner, key)
    if row is not None:
        row.status = "retired"
        db.flush()
    return row


def activate(db: Session, workspace_id: str, owner: str, entry_id: str, *, approved_by: str | None = None) -> tuple[AgentKnowledge, AgentKnowledge | None]:
    """Make version ``entry_id`` of ``owner``'s entry the active one again (restore / undo). Returns (row, retired)."""
    row = owned_row(db, workspace_id, owner, entry_id)
    if row is None:
        raise LookupError(entry_id)
    current = active_row(db, workspace_id, owner, row.key)
    if current is not None and current.id == row.id:
        return row, None
    if current is not None:
        current.status = "retired"
        db.flush()
    row.status = "active"
    if approved_by:
        row.approved_by, row.approved_at = approved_by, utcnow()
    db.flush()
    return row, current


# ------------------------------------------------------------------------------------ propose_kb_change
def _proposal(ctx: AgentContext, payload: dict[str, Any]) -> tuple[str, str, str]:
    owner = agent_key_of(ctx)
    if not owner:
        raise ToolError("Only an agent can change its knowledge base.")
    claimed = payload.get("owner")
    if claimed and claimed != owner:
        raise ToolError(f"{owner} cannot change the knowledge of {claimed}: each agent changes only its own.")
    op = payload.get("op")
    if op not in KB_OPS:
        raise ToolError("op must be add, change or retire.")
    key = str(payload.get("key") or "").strip()[:MAX_KEY]
    if not key:
        raise ToolError("The proposal needs the key of the entry.")
    if not str(payload.get("reason") or "").strip():
        raise ToolError("The proposal needs a reason.")
    if payload.get("entryId"):
        try:
            owned_row(ctx.db, ctx.workspace_id, owner, str(payload["entryId"]))
        except KnowledgeOwnershipError as exc:
            raise ToolError(str(exc)) from None
    return owner, op, key


def kb_dry_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    owner, op, key = _proposal(ctx, payload)
    current = active_row(ctx.db, ctx.workspace_id, owner, key)
    return {"op": op, "key": key, "currentVersion": current.version if current else None, "before": current.body if current else None,
            "after": payload.get("body") if op != "retire" else None}


def kb_run(ctx: AgentContext, payload: dict[str, Any]) -> dict[str, Any]:
    owner, op, key = _proposal(ctx, payload)
    db, ws = ctx.db, ctx.workspace_id
    current = active_row(db, ws, owner, key)
    if op == "add" and current is not None:
        raise ToolError(f"{key} already exists (version {current.version}); propose a change instead.")
    if op in ("change", "retire") and current is None:
        raise ToolError(f"{key} is not an active entry of {owner}.")
    base = payload.get("baseVersion")
    if base is not None and current is not None and int(base) != current.version:
        raise ToolError(f"{key} changed since this was proposed (now version {current.version}); the agent will propose again.")
    reason = str(payload.get("reason") or "").strip()
    if op == "retire":
        retire(db, ws, owner, key)
        return {"op": op, "key": key, "retiredId": current.id, "version": current.version,
                "undo": {"activated": None, "previous": current.id}}
    try:
        row, previous = new_version(db, ws, owner, key, body=payload.get("body"), kind=payload.get("kind"), source="learned",
                                    approved_by=ctx.member_id, note=reason, action_id=getattr(ctx, "action_id", None))
    except ValueError as exc:
        raise ToolError(str(exc)) from None
    return {"op": op, "key": key, "entryId": row.id, "version": row.version,
            "undo": {"activated": row.id, "previous": previous.id if previous else None}}


def kb_undo(ctx: AgentContext, payload: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
    owner = agent_key_of(ctx)
    db, ws = ctx.db, ctx.workspace_id
    try:
        activated = owned_row(db, ws, owner, undo["activated"]) if undo.get("activated") else None
        previous = owned_row(db, ws, owner, undo["previous"]) if undo.get("previous") else None
    except KnowledgeOwnershipError as exc:
        raise ToolError(str(exc)) from None
    key = (activated or previous).key if (activated or previous) else payload.get("key")
    current = active_row(db, ws, owner, key) if key else None
    if current is not None and (activated is None or current.id != activated.id):
        raise ToolError(f"{key} was changed again after this proposal (version {current.version} is active); restore a version on the agent's panel.")
    if activated is not None and activated.status == "active":
        activated.status = "retired"
        db.flush()
    if previous is not None:
        activate(db, ws, owner, previous.id, approved_by=ctx.member_id)
    return {"key": key, "restoredVersion": previous.version if previous else None, "retiredVersion": activated.version if activated else None}


def kb_proposal(kb: Knowledge, op: str, key: str, *, reason: str, body: dict[str, Any] | None = None, kind: str | None = None,
                confidence: float = 0.6, evidence: list[dict[str, Any]] | None = None) -> Any:
    """A ``propose_kb_change`` proposal for the agent's OWN entry ``key``, with the before/after the approval card shows."""
    from .base import ProposedAction

    current = kb._by_key.get(key)
    payload = {"owner": kb.owner, "op": op, "key": key, "reason": reason, "kind": kind or (current or {}).get("kind"),
               "before": copy.deepcopy(current["body"]) if current else None, "after": copy.deepcopy(body) if op != "retire" else None,
               "baseVersion": current["version"] if current else None}
    if op != "retire":
        payload["body"] = copy.deepcopy(body)
    return ProposedAction(kind=KB_TOOL, payload=payload, rationale=reason, evidence=list(evidence or []), confidence=confidence,
                          risk="medium", fingerprint=f"kb:{kb.owner}:{key}:{op}:{(current or {}).get('version', 0)}",
                          target_type="agent_knowledge", target_id=key[:64])


register(Tool(
    name=KB_TOOL, risk="medium", permission="settings:manage", requires_approval=True,
    description=("Add, change or retire one entry of the agent's OWN knowledge base, with a reason. Always waits for a person; "
                 "approving activates the new version and retires the old one, Undo re-activates the previous version."),
    run=kb_run, dry_run=kb_dry_run, undo=kb_undo,
))


# --------------------------------------------------------------------------------------- API read model
def entry_out(row: AgentKnowledge, names: dict[str, str] | None = None) -> dict[str, Any]:
    names = names or {}
    return {"id": row.id, "agentKey": row.owner_agent_key, "kind": row.kind, "key": row.key, "body": row.body or {}, "version": row.version,
            "status": row.status, "source": row.source, "note": row.note, "actionId": row.action_id,
            "createdBy": row.created_by, "createdByName": names.get(row.created_by or ""),
            "approvedBy": row.approved_by, "approvedByName": names.get(row.approved_by or ""),
            "approvedAt": _iso(row.approved_at), "createdAt": _iso(row.created_at), "updatedAt": _iso(row.updated_at)}
