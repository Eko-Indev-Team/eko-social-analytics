"""Advertising account health and spending eligibility (Unit 5, P0-3; D-11 spending policy).

One central check runs before every operation that can create or enable expenditure (publish, activate, resume, a
budget increase) and is shown to people on demand (``GET /ads/studio/drafts/{id}/eligibility``). Every check reports
``ok``, ``blocked``, ``unknown`` or ``not_applicable``. **The policy is fail-closed: an action is eligible only when
every required check is ``ok``** — unknown or unavailable information (Meta unreachable, a field Meta did not return,
a credential never checked) is never shown or treated as healthy.

What is checked (only what Meta documents and returns; nothing is invented):

* workspace is live (demo workspaces never change Meta, DEMO-2);
* a workspace credential is connected, decryptable, not revoked, of the current generation, and its scheduled health
  verdict (Unit 4) is not negative; the live ad-account read below is the current proof that it works;
* the selected ad account is authorized (task ADVERTISE / MANAGE, granular ``ads_management``);
* the ad account, read live: ``account_status`` must be 1 (ACTIVE) — every other value (disabled, unsettled payment,
  pending risk review, pending settlement, grace period, closure…) blocks; ``disable_reason`` is shown; a reached
  ``spend_cap`` (compared in Meta's own units with ``amount_spent``) blocks; the account ``currency`` must be INR (NADIA
  budgets are rupees). Billing details beyond these fields (``funding_source_details``) need extra Meta access and are
  not read: they are listed as "not available", never as healthy;
* the Facebook Page (Facebook placements, lead forms) and the Instagram identity (Instagram placements) are selected;
* the workspace spending policy (D-11): a daily limit set by an Owner/Admin; unset ⇒ nothing may start spending, and the
  daily budget must not exceed it. No amount is chosen by NADIA;
* no unresolved advertising operation on the same ad;
* compliance: the special ad category is declared (X-13 / D-12) and its targeting restrictions hold; the objective
  combination is supported (P0-9).

Pausing is a safety action: it is never blocked by spending checks (only by the workspace mode, ownership and the
credential).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError
from app.models import AdsSpendingPolicy, AdsStudioDraft, InstagramConnection
from app.models.credentials import CredentialHealth
from app.services.common import utcnow

OK, BLOCKED, UNKNOWN, NA = "ok", "blocked", "unknown", "not_applicable"
SPEND_ACTIONS = ("publish", "activate", "resume", "budget_increase")

ACCOUNT_STATUS = {
    1: "Active", 2: "Disabled", 3: "Unsettled (a payment problem)", 7: "Pending risk review", 8: "Pending settlement",
    9: "In grace period", 100: "Pending closure", 101: "Closed", 201: "Any active", 202: "Any closed",
}
DISABLE_REASON = {
    0: None, 1: "Ads integrity policy", 2: "Ads IP review", 3: "Payment risk", 4: "Gray account shut down", 5: "Ads AFC review",
    6: "Business integrity", 7: "Permanently closed", 8: "Unused reseller account", 9: "Unused account", 10: "Umbrella ad account",
    11: "Business Manager integrity policy", 12: "Misrepresented ad account", 13: "Legal entity de-share", 14: "Context thread review",
    15: "Compromised ad account",
}


class NotEligible(ConflictError):
    code = "not_eligible"


@dataclass
class Check:
    key: str
    status: str
    message: str
    required: bool = True

    def as_dict(self) -> dict:
        return {"key": self.key, "status": self.status, "message": self.message, "required": self.required}


@dataclass
class Eligibility:
    action: str
    checks: list[Check] = field(default_factory=list)
    account: dict[str, Any] | None = None
    evaluated_at: datetime = field(default_factory=utcnow)

    @property
    def eligible(self) -> bool:
        return all(c.status in (OK, NA) for c in self.checks if c.required)

    def blocking(self) -> list[Check]:
        return [c for c in self.checks if c.required and c.status not in (OK, NA)]

    def as_dict(self) -> dict:
        return {"action": self.action, "eligible": self.eligible, "checks": [c.as_dict() for c in self.checks],
                "account": self.account, "evaluatedAt": self.evaluated_at.isoformat(timespec="seconds"),
                "blocking": [c.key for c in self.blocking()]}

    def raise_if_blocked(self) -> None:
        if not self.eligible:
            first = self.blocking()[0]
            raise NotEligible(first.message, details={"eligibility": self.as_dict()})


# ------------------------------------------------------------------------------------------------ spending policy
def spending_policy(db: Session) -> AdsSpendingPolicy | None:
    return db.scalar(select(AdsSpendingPolicy).limit(1))


def policy_out(row: AdsSpendingPolicy | None, names: dict[str, str] | None = None) -> dict:
    if row is None or row.max_daily_budget is None:
        return {"maxDailyBudget": None, "currency": "INR", "configured": False, "note": row.note if row else None, "updatedAt": None,
                "updatedBy": None,
                "message": "No daily spending limit is set for this workspace: nothing can start spending until an Owner or Admin sets one."}
    return {"maxDailyBudget": float(row.max_daily_budget), "currency": row.currency, "configured": True, "note": row.note,
            "updatedAt": row.updated_at.isoformat(timespec="seconds") if row.updated_at else None,
            "updatedBy": (names or {}).get(row.updated_by_member_id or ""), "message": None}


def set_spending_policy(db: Session, *, workspace_id: str, member_id: str, max_daily_budget: float | None, note: str | None) -> AdsSpendingPolicy:
    from app.services.audit import record_user_change

    row = db.scalar(select(AdsSpendingPolicy).with_for_update().limit(1))
    before = float(row.max_daily_budget) if row is not None and row.max_daily_budget is not None else None
    if row is None:
        row = AdsSpendingPolicy(workspace_id=workspace_id)
        db.add(row)
    row.max_daily_budget = max_daily_budget
    row.note = (" ".join((note or "").split()) or None)
    row.updated_by_member_id = member_id
    row.updated_at = utcnow()
    db.flush()
    record_user_change(
        db, category="campaigns", kind="Ad Updated", icon="campaign", title="Advertising spending limit changed",
        summary=f"Daily advertising spending limit: {'not set' if before is None else f'₹{before:g}'} → "
                f"{'not set' if max_daily_budget is None else f'₹{max_daily_budget:g}'}.",
        target_label="Spending limit", target_to="/ads/studio", module="Ads",
        payload={"type": "ADS_SPENDING_POLICY", "before": before, "after": max_daily_budget},
        narrative_suffix=("This limit alone never starts an ad: each activation still needs an explicit confirmation. Lowering it does "
                          "not pause ads that are already running."))
    return row


# ------------------------------------------------------------------------------------------------ aggregate exposure
def configured_exposure(db: Session, *, exclude_draft_id: str | None = None) -> float:
    """Sum of the **configured daily budgets** of the workspace's NADIA-managed ads that are, or may be, running.

    Conservative by construction — an ad counts while there is any doubt that it has stopped:

    * an active draft;
    * a draft with an open (pending, in-flight, unknown or awaiting a person) activate / resume — it may have applied;
    * a draft with any open operation started while it was active (an unconfirmed **pause** releases nothing until Meta
      or a person confirms it; an unconfirmed budget or name change keeps it counted);
    * a draft whose latest activation or resume ended ``partial`` (some objects were set active on Meta);
    * the higher of the current and requested budget for an open budget change.

    Not included, by design: ads NADIA did not publish (synced from Ads Manager; their budgets are not managed here) and
    **actual spend** — Meta's reported spend and the account spend cap are separate checks (see ``account_checks``)."""
    total = sum(budget for draft_id, budget in exposure_by_draft(db).items() if draft_id != exclude_draft_id)
    return round(total, 2)


def exposure_by_draft(db: Session) -> dict[str, float]:
    """The NADIA-managed live drafts that are, or may be, running, with their configured daily budget (the conservative
    rules of :func:`configured_exposure`). Also used to warn that ads may keep running after a disconnect (P1-19)."""
    from app.models import AdsOperation
    from app.models.ads import ADS_OPERATION_OPEN_STATES

    open_ops: dict[str, list] = {}
    latest: dict[str, AdsOperation] = {}
    rows = db.scalars(select(AdsOperation).where(AdsOperation.draft_id.is_not(None))
                      .order_by(AdsOperation.attempt_started_at.asc().nulls_first(), AdsOperation.created_at.asc()))
    for op in rows:
        latest[op.draft_id] = op
        if op.state in ADS_OPERATION_OPEN_STATES:
            open_ops.setdefault(op.draft_id, []).append(op)
    out: dict[str, float] = {}
    for draft in db.scalars(select(AdsStudioDraft).where(AdsStudioDraft.mode == "live")):
        budget = float((draft.targeting or {}).get("daily_budget") or 0)
        ops = open_ops.get(draft.id, [])
        last = latest.get(draft.id)
        running = (draft.status == "active"
                   or any(o.operation in ("activate", "resume") for o in ops)
                   or any((o.request or {}).get("previous_draft_status") == "active" for o in ops)
                   or (last is not None and last.operation in ("activate", "resume") and last.state == "rejected"
                       and last.error_class == "partial"))
        if running:
            requested = [float((o.request or {}).get("daily_budget") or 0) for o in ops if o.operation == "budget"]
            out[draft.id] = max([budget, *requested])
    # Several ads, one budget: ads added to an existing ad set share that ad set's budget. When the ad set is a NADIA
    # draft's own and that draft is already counted, the shared budget is not counted twice.
    # Two such drafts on the same ad set count it once (the higher figure).
    seen: dict[str, str] = {}
    for draft in db.scalars(select(AdsStudioDraft).where(AdsStudioDraft.mode == "live", AdsStudioDraft.id.in_(list(out)))
                            .order_by(AdsStudioDraft.id)):
        target = (draft.brief or {}).get("target") or {}
        if target.get("mode") != "existing_ad_set":
            continue
        ad_set = str(target.get("ad_set_id"))
        owner = db.scalar(select(AdsStudioDraft.id).where(AdsStudioDraft.mode == "live", AdsStudioDraft.meta_ids["ad_set_id"].astext == ad_set))
        if owner is not None and owner in out:
            out.pop(draft.id, None)
        elif ad_set in seen:
            keep = seen[ad_set]
            out[keep] = max(out[keep], out.pop(draft.id))
        else:
            seen[ad_set] = draft.id
    return out


def shares_counted_budget(db: Session, draft: AdsStudioDraft) -> bool:
    """Ads added to an existing ad set whose budget is already in the exposure through another running draft."""
    target = (draft.brief or {}).get("target") or {}
    if target.get("mode") != "existing_ad_set":
        return False
    ad_set = str(target.get("ad_set_id"))
    counted = [k for k in exposure_by_draft(db) if k != draft.id]
    if not counted:
        return False
    for other in db.scalars(select(AdsStudioDraft).where(AdsStudioDraft.id.in_(counted))):
        if str((other.meta_ids or {}).get("ad_set_id")) == ad_set or (
                ((other.brief or {}).get("target") or {}).get("mode") == "existing_ad_set"
                and str(((other.brief or {}).get("target") or {}).get("ad_set_id")) == ad_set):
            return True
    return False


def aggregate_check(db: Session, draft: AdsStudioDraft, daily_budget: float) -> Check:
    policy = spending_policy(db)
    limit = float(policy.max_daily_budget) if policy is not None and policy.max_daily_budget is not None else None
    if limit is None:
        return Check("workspace_aggregate", BLOCKED, "No daily spending limit is set for this workspace. An Owner or Admin must set one first.")
    others = configured_exposure(db, exclude_draft_id=draft.id)
    if shares_counted_budget(db, draft):
        daily_budget = 0.0  # its ad set's budget is already counted (a NADIA draft's ad set, or other new ads in it)
    if others + daily_budget > limit + 0.005:
        return Check("workspace_aggregate", BLOCKED, f"Together with the ads already running (₹{others:g} a day), this ad (₹{daily_budget:g}) "
                     f"would exceed the workspace limit of ₹{limit:g} a day.")
    return Check("workspace_aggregate", OK, f"All NADIA-managed ads together stay within the workspace limit (₹{others + daily_budget:g} of "
                 f"₹{limit:g} a day, configured budgets).")


def lock_workspace_spending(db: Session, workspace_id: str) -> None:
    """Serialize spend-enabling admissions per workspace (transaction-scoped advisory lock; released at commit). Taken
    only around database work, never across a Meta call."""
    from sqlalchemy import func

    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"nadia-ads-spend:{workspace_id}"))))


# ------------------------------------------------------------------------------------------------ evaluation
def _health(db: Session, kind: str, connection_id: str) -> str | None:
    return db.scalar(select(CredentialHealth.status).where(CredentialHealth.kind == kind, CredentialHealth.connection_id == connection_id))


def _num(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value)) if value is not None and str(value) != "" else None
    except InvalidOperation:
        return None


def account_checks(raw: dict | None, error: str | None) -> tuple[list[Check], dict | None]:
    """Checks from the live ad-account read. ``raw`` None ⇒ the read failed (``error``): every check is unknown."""
    if raw is None:
        why = error or "Meta could not be reached"
        return ([Check("account_status", UNKNOWN, f"The ad account's status could not be read from Meta ({why}). Spending stays blocked."),
                 Check("spend_cap", UNKNOWN, "The ad account's spending cap could not be read."),
                 Check("currency", UNKNOWN, "The ad account's currency could not be read.")], None)
    checks: list[Check] = []
    status = raw.get("account_status")
    try:
        code = int(status) if status is not None else None
    except (TypeError, ValueError):
        code = None
    reason_code = raw.get("disable_reason")
    try:
        reason = DISABLE_REASON.get(int(reason_code)) if reason_code is not None else None
    except (TypeError, ValueError):
        reason = None
    if code is None:
        checks.append(Check("account_status", UNKNOWN, "Meta did not return the ad account's status. Spending stays blocked."))
    elif code == 1:
        checks.append(Check("account_status", OK, "The ad account is active."))
    else:
        label = ACCOUNT_STATUS.get(code, f"status {code}")
        checks.append(Check("account_status", BLOCKED, f"The ad account is not active ({label}"
                            + (f"; reason: {reason}" if reason else "") + "). Fix it in Meta Business Settings."))
    cap, spent = _num(raw.get("spend_cap")), _num(raw.get("amount_spent"))
    if cap is None:
        checks.append(Check("spend_cap", UNKNOWN, "Meta did not return the ad account's spending cap. Spending stays blocked."))
    elif cap == 0:
        checks.append(Check("spend_cap", OK, "The ad account has no spending cap."))
    elif spent is None:
        checks.append(Check("spend_cap", UNKNOWN, "Meta did not return how much the account has spent against its cap."))
    elif spent >= cap:
        checks.append(Check("spend_cap", BLOCKED, "The ad account has reached its spending cap. Raise it in Meta Ads Manager."))
    else:
        checks.append(Check("spend_cap", OK, "The ad account is below its spending cap."))
    currency = raw.get("currency")
    if not currency:
        checks.append(Check("currency", UNKNOWN, "Meta did not return the ad account's currency."))
    elif str(currency).upper() != "INR":
        checks.append(Check("currency", BLOCKED, f"The ad account's currency is {currency}; NADIA budgets are in rupees (INR) only."))
    else:
        checks.append(Check("currency", OK, "The ad account uses INR."))
    checks.append(Check("billing_details", NA, "Payment method details are not read (Meta requires extra access); payment problems "
                        "show up in the account status above.", required=False))
    account = {"accountStatus": code, "accountStatusLabel": ACCOUNT_STATUS.get(code) if code is not None else None,
               "disableReason": reason, "currency": currency, "spendCap": raw.get("spend_cap"), "amountSpent": raw.get("amount_spent"),
               "name": raw.get("name"), "source": "meta", "readAt": utcnow().isoformat(timespec="seconds")}
    return checks, account


def evaluate(db: Session, settings: Settings, draft: AdsStudioDraft | None, *, workspace_id: str, action: str,
             daily_budget: float | None = None, transport=None, read_account: bool = True,
             instagram_account_id: str | None = None) -> Eligibility:
    """The central check. ``draft`` None ⇒ a synced (non-Ad Studio) Meta object of the workspace (agent budget moves)."""
    from app.services.demo_policy import is_demo_workspace
    from app.services.facebook import business

    from . import controls, operations
    from .studio import compatibility, special_categories
    from .studio import service as studio

    result = Eligibility(action=action)
    add = result.checks.append
    spend = action in SPEND_ACTIONS

    if is_demo_workspace(db, workspace_id):
        add(Check("workspace_mode", BLOCKED, "This is the demonstration workspace: NADIA never changes Meta from it."))
        return result
    from app.services.demo_policy import READ_ONLY_MESSAGE, integration_read_only

    if integration_read_only():  # Wave 0 B5: the UI disables the action and shows why; the server refuses it anyway
        add(Check("integration_mode", BLOCKED, READ_ONLY_MESSAGE))
        return result
    add(Check("workspace_mode", OK, "Live workspace."))

    # credential
    snapshot = controls.credential_snapshot(db, settings, draft, workspace_id=workspace_id, instagram_account_id=instagram_account_id)
    kind = snapshot.get("kind")
    if kind is None:
        add(Check("credential", BLOCKED, "No Meta advertising credential is connected for this workspace. Connect the Facebook business "
                  "(Settings → Facebook) with an ad account."))
        return result
    credential_ok = True
    try:
        controls.verify_credential(db, settings, snapshot, publish=True, transport=transport)
    except Exception as exc:  # BusinessAccessError, StudioNotConfiguredError, CredentialMismatch
        credential_ok = False
        add(Check("credential", BLOCKED, getattr(exc, "message", None) or str(exc) or "The Meta credential cannot be used."))
    if credential_ok:
        add(Check("credential", OK, {"facebook_business": "Facebook business connection (workspace credential).",
                                     "instagram": "Connected Instagram account (Meta Unified login).",
                                     "server": "Server credential bound to this workspace (META_ADS_WORKSPACE_ID, legacy)."}[kind]))
    health_kind = {"facebook_business": "facebook_business", "instagram": "instagram"}.get(kind)
    if health_kind:
        conn_id = workspace_id if kind == "facebook_business" else snapshot.get("connection_id") or ""
        verdict = _health(db, health_kind, conn_id)
        if verdict in ("invalid", "insufficient_permissions"):
            add(Check("credential_health", BLOCKED, "The scheduled credential check found this credential invalid or missing "
                      "permissions. Reconnect it."))
        elif verdict in ("valid", "expiring"):
            add(Check("credential_health", OK, "The scheduled credential check passed" + (" (expiring soon)." if verdict == "expiring" else ".")))
        else:
            add(Check("credential_health", UNKNOWN, "The scheduled credential check has no verdict yet; the live ad-account read "
                      "below is used as the current proof.", required=False))
    add(Check("ad_account", OK if snapshot.get("ad_account_id") else BLOCKED,
              f"Ad account act_{snapshot['ad_account_id']}." if snapshot.get("ad_account_id") else "No ad account is selected."))

    # live account read (only when the credential itself is usable)
    if credential_ok and snapshot.get("ad_account_id") and read_account:
        raw, error = None, None
        try:
            with controls.read_client(db, settings, snapshot, transport=transport) as client:
                raw = client.account_health()
        except Exception as exc:  # noqa: BLE001 — unavailable ⇒ unknown, never healthy
            error = getattr(exc, "safe_message", None) or exc.__class__.__name__
        checks, result.account = account_checks(raw, error)
        for c in checks:
            c.required = spend or c.key == "account_status"
            result.checks.append(c)
    elif spend:
        add(Check("account_status", UNKNOWN, "The ad account could not be checked. Spending stays blocked."))

    # assets and compliance for a draft
    if draft is not None:
        platform = draft.platform or "both"
        row = business.connection(db, workspace_id) if kind == "facebook_business" else None
        lead_form = studio.destination_of(draft).get("type") == "lead_form"
        if action == "publish":
            page_needed = platform in ("facebook", "both") or lead_form
            page_id = row.page_id if row is not None else (settings.meta_ads_page_id if kind == "server" else None)
            if page_needed:
                add(Check("page", OK if page_id else BLOCKED, "Facebook Page selected." if page_id else
                          "Facebook placements and lead forms need the workspace's Facebook Page."))
            if platform in ("instagram", "both") and kind == "facebook_business":
                actor = row.instagram_actor_id if row is not None else None
                if platform == "instagram" and not actor:
                    add(Check("instagram_identity", BLOCKED, "Choose the Instagram account the ad runs as (Facebook settings)."))
                else:
                    add(Check("instagram_identity", OK if actor else NA, "Instagram identity selected; it is re-checked with Meta when "
                              "publishing." if actor else "No Instagram identity: the ad names only the Page.", required=platform == "instagram"))
            if kind == "instagram":
                conn = db.get(InstagramConnection, snapshot.get("connection_id") or "")
                add(Check("instagram_identity", OK if conn is not None else BLOCKED, "Connected Instagram account." if conn else
                          "The Instagram account is no longer connected."))
            target = (draft.brief or {}).get("target") or {}
            if target.get("mode") == "existing_ad_set":
                # New ads in an existing ad set keep its objective, optimisation and destination (checked when read).
                add(Check("objective", OK if target.get("supported") else BLOCKED,
                          "The new ads use the existing ad set's objective and destination; NADIA does not change them."
                          if target.get("supported") else (target.get("reason") or "This ad set does not fit a website ad.")))
            else:
                combo = compatibility.evaluate((draft.brief or {}).get("objective") or "leads", "lead_form" if lead_form else "website",
                                               pixel_configured=bool(settings.meta_ads_pixel_id))
                add(Check("objective", OK if combo.status == compatibility.SUPPORTED else BLOCKED,
                          "Objective, optimisation and destination are a supported combination." if combo.status == compatibility.SUPPORTED
                          else (combo.reason or "This combination is not supported.")))
        decl = special_categories.declaration_of(draft.brief)
        if action in ("publish", "activate", "resume", "budget_increase"):
            if decl is None:
                add(Check("special_ad_category", BLOCKED, special_categories.D12_NOTE))
            else:
                problems = special_categories.violations(decl["categories"], ((draft.payload or {}).get("ad_set") or {}).get("targeting") or
                                                         (draft.targeting or {}).get("meta_targeting") or {})
                if not problems:
                    from .studio import existing

                    mismatch = existing.category_mismatch(draft)
                    problems = [{"message": mismatch}] if mismatch else []
                add(Check("special_ad_category", BLOCKED if problems else OK,
                          problems[0]["message"] if problems else f"Declared: {', '.join(decl['categories'])} (by {decl.get('declared_by') or 'an Admin'})."))
        target = operations.draft_target(draft.id)
        open_op = operations.open_operation(db, target)
        add(Check("operations", BLOCKED if open_op is not None else OK,
                  "An earlier change to this ad is unconfirmed or still being sent." if open_op is not None else "No unresolved change."))

    # spending policy (D-11)
    if action in ("activate", "resume", "budget_increase"):
        policy = spending_policy(db)
        limit = float(policy.max_daily_budget) if policy is not None and policy.max_daily_budget is not None else None
        budget = daily_budget if daily_budget is not None else (float((draft.targeting or {}).get("daily_budget") or 0) if draft else None)
        if limit is None:
            add(Check("spending_policy", BLOCKED, "No daily spending limit is set for this workspace. An Owner or Admin must set one first."))
        elif budget is None or budget <= 0:
            add(Check("spending_policy", BLOCKED, "The daily budget is unknown."))
        elif budget > limit + 0.005:
            add(Check("spending_policy", BLOCKED, f"The daily budget ₹{budget:g} is above the workspace limit of ₹{limit:g}."))
        else:
            add(Check("spending_policy", OK, f"The daily budget ₹{budget:g} is within the workspace limit of ₹{limit:g}."))
        if draft is not None and budget:
            add(aggregate_check(db, draft, float(budget)))
    return result
