"""Batch 17 M5 (P1-10): detailed targeting (interests and behaviours) and Meta's audience estimate.

Documented contracts (Marketing API targeting pages, examples v25.0–v27.0; none names v26.0):
- ``GET /search?type=adinterest&q=…&limit=…`` → rows with ``id``, ``name``, ``path``.
- ``GET /search?type=adTargetingCategory&class=behaviors`` → every behaviour (``q`` is ignored, so NADIA filters by name),
  with ``id``, ``name``, ``path``, ``audience_size_lower_bound``/``upper_bound``.
- ``targeting.flexible_spec = [{"interests": [{"id", "name"}], "behaviors": [...]}]``: options inside one object are OR-ed;
  ``name`` is optional, ``id`` is what Meta uses.
- ``GET /act_X/delivery_estimate`` needs ``optimization_goal`` and ``targeting_spec``. It is a read.

Assumptions that need live verification (not on the reference pages):
- The fields of a delivery estimate row. NADIA reads ``estimate_mau_lower_bound`` / ``estimate_mau_upper_bound`` /
  ``estimate_ready``, and shows "unavailable" when the answer does not match exactly.
- Which token permission the searches need (the pages pass an access token but do not say).

Not offered: interest or behaviour exclusions (no documented format) and suggestions. Special ad categories: detailed
targeting stays refused (``special_categories.violations``; Meta permits only a pre-approved interest list NADIA cannot
check, so it fails closed — D-12).
"""

from __future__ import annotations

import json
import re

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import UnprocessableError
from app.models import AdsStudioDraft
from app.services.demo_policy import is_demo_workspace

from .meta import MetaPublishError, MetaStudioClient

KINDS = ("interests", "behaviors")
LIMIT = 25
_ID = re.compile(r"^\d{1,20}$")
UNVERIFIED_ESTIMATE = ("Meta's estimate of monthly people reached. The answer's field names are not on Meta's reference page "
                       "and need checking with a real account; anything unexpected is shown as unavailable.")


def _query(q: str) -> str:
    q = " ".join((q or "").split())
    if not 2 <= len(q) <= 100:
        raise UnprocessableError("Type 2 to 100 characters to search.", details={"field": "q"})
    return q


def _bound(value) -> int | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _row(raw: dict, kind: str) -> dict | None:
    """Only rows with a numeric id and a name; nothing else Meta sends is passed on."""
    if not isinstance(raw, dict):
        return None
    oid, name = str(raw.get("id") or ""), raw.get("name")
    if not _ID.match(oid) or not isinstance(name, str) or not name.strip():
        return None
    path = [p for p in (raw.get("path") or []) if isinstance(p, str)][:6]
    return {"id": oid, "name": name.strip()[:200], "kind": kind, "path": path,
            "audience_lower": _bound(raw.get("audience_size_lower_bound")),
            "audience_upper": _bound(raw.get("audience_size_upper_bound"))}


def _client(db: Session, settings: Settings, workspace_id: str, transport, ad_account_id: str | None = None) -> MetaStudioClient:
    """A read-only client on the workspace's own credential (never another workspace's — D-3)."""
    from . import service  # local import: service imports this package's modules

    scoped = service.ads_sync.credentials(db, settings, workspace_id, publish=True, ad_account_id=ad_account_id)
    cfg = service.meta_config(scoped)
    if service.business.connection(db, workspace_id) is not None and settings.facebook_app_secret:
        cfg.app_secret = settings.facebook_app_secret.get_secret_value()
    return MetaStudioClient(cfg, transport=transport, read_only=True)


def _unavailable(reason: str, note: str, **extra) -> dict:
    return {"available": False, "reason": reason, "note": note, **extra}


def search(db: Session, settings: Settings, workspace_id: str, *, q: str, kind: str, transport=None) -> dict:
    """Interests or behaviours matching ``q`` (AC-P1-10c). Demo workspaces and unconfigured ones never call Meta."""
    q = _query(q)
    if kind not in KINDS:
        raise UnprocessableError("Search interests or behaviors.", details={"field": "kind"})
    base = {"q": q, "kind": kind, "results": []}
    if is_demo_workspace(db, workspace_id):
        return {**base, **_unavailable("demo", "Sample workspace: detailed targeting search needs a connected Facebook business.")}
    from . import service

    try:
        client = _client(db, settings, workspace_id, transport)
    except (service.StudioNotConfiguredError, service.business.BusinessAccessError):
        return {**base, **_unavailable("not_configured", "Connect a Facebook business and an ad account to search Meta's targeting.")}
    try:
        with client:
            if kind == "interests":
                data = client._request("GET", "/search", params={"type": "adinterest", "q": q, "limit": LIMIT})
                rows = [r for r in (_row(x, kind) for x in data.get("data") or []) if r]
            else:
                data = client._request("GET", "/search", params={"type": "adTargetingCategory", "class": "behaviors"})
                needle = q.casefold()
                rows = [r for r in (_row(x, kind) for x in data.get("data") or []) if r and needle in r["name"].casefold()]
    except MetaPublishError as exc:
        return {**base, **_unavailable("meta_error", exc.safe_message)}
    return {**base, "results": rows[:LIMIT], "available": True, "reason": None,
            "note": "From Meta's targeting search. Meta does not return every option for a search."}


def flexible_spec(detailed: list[dict] | None) -> list[dict]:
    """One flexible_spec group: the chosen interests OR behaviours (AC-P1-10a). Ids only from search (validated digits)."""
    group: dict[str, list[dict]] = {}
    seen: set[tuple[str, str]] = set()
    for item in detailed or []:
        kind, oid = item.get("kind"), str(item.get("id") or "")
        if kind not in KINDS or not _ID.match(oid) or (kind, oid) in seen:
            continue
        seen.add((kind, oid))
        group.setdefault(kind, []).append({"id": oid, "name": str(item.get("name") or "")[:200]})
    return [group] if group else []


def apply(targeting: dict) -> None:
    """Put the chosen options into the Meta targeting object (flexible_spec needs geo_locations, which resolve always sets)."""
    spec = flexible_spec(targeting.get("detailed_targeting"))
    targeting["detailed_targeting"] = [{"kind": k, **o} for g in spec for k, opts in g.items() for o in opts]
    if spec:
        targeting["meta_targeting"]["flexible_spec"] = spec
    else:
        targeting["meta_targeting"].pop("flexible_spec", None)


def estimate(db: Session, settings: Settings, draft: AdsStudioDraft, *, transport=None) -> dict:
    """Meta's delivery estimate for the draft's exact targeting, or "unavailable" (AC-P1-10b). A read; never a write."""
    ad_set = (draft.payload or {}).get("ad_set") or {}
    goal, spec = ad_set.get("optimization_goal"), ad_set.get("targeting")
    base = {"lower": None, "upper": None, "ready": None}
    if is_demo_workspace(db, draft.workspace_id):
        return {**base, **_unavailable("demo", "Sample workspace: no estimate from Meta.")}
    if not goal or str(goal).startswith("<") or not isinstance(spec, dict):
        return {**base, **_unavailable("no_targeting", "This draft has no complete targeting to estimate.")}
    from . import service

    try:
        client = _client(db, settings, draft.workspace_id, transport, ad_account_id=draft.ad_account_id)
    except (service.StudioNotConfiguredError, service.business.BusinessAccessError):
        return {**base, **_unavailable("not_configured", "Connect a Facebook business and an ad account to get Meta's estimate.")}
    try:
        with client:
            data = client._request("GET", f"/{client.account}/delivery_estimate",
                                   params={"optimization_goal": goal, "targeting_spec": json.dumps(spec, separators=(",", ":"))})
    except MetaPublishError as exc:
        return {**base, **_unavailable("meta_error", exc.safe_message)}
    rows = data.get("data") if isinstance(data, dict) else None
    row = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    lower, upper = _bound(row.get("estimate_mau_lower_bound")), _bound(row.get("estimate_mau_upper_bound"))
    if lower is None or upper is None or lower > upper:
        return {**base, **_unavailable("unexpected_estimate", "Meta's answer did not include an estimate NADIA can read.")}
    ready = row.get("estimate_ready")
    return {"lower": lower, "upper": upper, "ready": ready if isinstance(ready, bool) else None, "available": True, "reason": None,
            "note": UNVERIFIED_ESTIMATE}
