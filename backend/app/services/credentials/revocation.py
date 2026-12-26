"""P1-19: Meta grant revocation on disconnect.

Disconnecting a Meta connection has two separate parts, recorded separately:

1. **Local access ends** (unchanged from earlier units, and always possible): the stored token is deleted, the
   credential generation is bumped (X-5), queued jobs are retired and running ones are fenced. Nothing at Meta is needed
   for this, and nothing that happens at Meta afterwards can restore it.
2. **The grant at Meta** may still exist. What NADIA can do about it depends on the credential (``CONTRACTS``):

   * ``facebook_user_permissions`` — a legacy Facebook Login grant (Page tokens obtained through a person's login). Meta
     documents ``DELETE /{app-scoped-user-id}/permissions`` with "a user access token or an app access token for the
     current app"; it removes every permission the person gave the app and invalidates their user tokens. NADIA uses the
     **app access token**, so no user credential is ever retained for revocation. Scope: everything authorized through
     that person's login, in every workspace — hence the shared-grant rule below.
   * ``business_integration`` — Facebook Login for Business (Business Integration System User): the business connection
     and the Unified Instagram login. Meta documents removal only in Business Settings → Integrations → Connected apps;
     no API is documented. **Not revoked by NADIA**: the person gets the manual steps.
   * ``instagram_login`` — Instagram API with Instagram Login: no revocation endpoint is documented. Manual steps.
   * ``unknown_identity`` — the grant cannot be identified (legacy rows without a provider user id). Never revoked
     automatically: a wrong guess could remove someone else's access. Manual steps.

   The server credential ``META_ADS_ACCESS_TOKEN`` is an operator credential and is never revoked by NADIA (X-7).

**Shared grants.** A revocation is sent only when no other *active* connection, in any workspace, uses the same grant
(the same app-scoped user id in any credential table — over-inclusive on purpose). The decision is taken under a
per-grant advisory lock held by the local disconnect transaction, so two concurrent disconnects of Pages that share a
grant produce exactly one revocation (the second sees the first's row), and a partial unique index allows one open
revocation per grant across all workspaces. Other workspaces are never named in any response.

**Sending.** After the local disconnect has committed, the sender takes the grant lock, re-checks that nobody
reconnected the grant meanwhile and that the workspace is live, records ``in_progress`` with a lease and commits (the
lock is released with that commit), then reacquires both grant and journal locks. The sender checks the lease
and current credentials again before one bounded attempt. Only test mode with a mock transport can transmit in Unit 6. The Facebook connect callback takes the same lock before storing tokens of a grant and refuses while a
removal of that grant is ``pending``, ``in_progress`` or ``unknown`` (a late execution would revoke the new grant), or
when a removal was sent after the authorization started (the token just obtained may already be invalid). So either the
reconnect commits first and the sender sees the grant in use (nothing sent), or the sender's ``in_progress`` commits
first and the reconnect is refused. A request already sent to Meta cannot be recalled; a timeout or 5xx is ``unknown``:
never reported as revoked and never retried automatically.

States: ``app.models.credentials.REVOCATION_STATES``.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.tenancy import CROSS_WORKSPACE_OPTION, bind_workspace
from app.models import (AdsOperation, AdsStudioDraft, CredentialRevocation, FacebookBusinessConnection, FacebookPage,
                        InstagramConnection)
from app.models.credentials import REVOCATION_OPEN_STATES
from app.services.common import utcnow
from app.services.demo_policy import assert_provider_write, is_demo_workspace, provider_writes

logger = logging.getLogger("nadia.credentials.revocation")

GRAPH_HOST = "https://graph.facebook.com"
LEASE = timedelta(minutes=5)


@dataclass(frozen=True)
class Contract:
    key: str
    automated: bool
    documented: str            # what Meta's documentation says (or does not)
    endpoint: str | None
    auth: str | None
    scope: str
    manual: str                # key of the manual removal steps the interface shows
    verified: str = "documented, mocked; not live verified (ADS-L1)"


CONTRACTS: dict[str, Contract] = {
    "facebook_user_permissions": Contract(
        "facebook_user_permissions", True,
        "Graph API user permissions edge and Facebook Login 'request-revoke' guide: DELETE /{user-id}/permissions 'must be "
        "made with a valid user access token or an app access token for the current app'; any user access token for the "
        "person is invalidated; success is `true` (the reference also shows {success: bool}).",
        "DELETE /{app-scoped-user-id}/permissions", "app access token (app id | app secret)",
        "Every permission the person granted to NADIA's Facebook app: all Pages and features authorized through that "
        "login, in every workspace.", "facebook_user"),
    "business_integration": Contract(
        "business_integration", False,
        "Facebook Login for Business: a business client invalidates Business Integration System User tokens in Business "
        "Settings > Integrations > Connected apps by removing the app. No revocation API is documented.",
        None, None, "The whole business integration: every asset the business assigned to NADIA.", "business_integration",
        "manual only; automated contract unverified"),
    "instagram_login": Contract(
        "instagram_login", False,
        "Instagram API with Instagram Login documents token exchange and refresh only; no revocation endpoint and no "
        "deauthorize callback are documented.",
        None, None, "The Instagram professional account's authorization of NADIA.", "instagram_login",
        "not documented (manual only)"),
    "unknown_identity": Contract(
        "unknown_identity", False,
        "The connection does not record which grant it belongs to (connected before this was stored, or Meta did not "
        "return the user id), so NADIA cannot tell which grant to remove or who else depends on it.",
        None, None, "Unknown.", "unknown"),
}


class DisconnectConfirmationRequired(ConflictError):
    code = "disconnect_confirmation_required"


class RevocationNotAllowed(ConflictError):
    code = "revocation_not_allowed"


# ------------------------------------------------------------------------------------------------ grant identity
def grant_hash(app_id: str | None, subject: str | None) -> str | None:
    if not app_id or not subject:
        return None
    return hashlib.sha256(f"facebook_user:{app_id}:{subject}".encode()).hexdigest()


def lock_grant(db: Session, ghash: str | None) -> None:
    """Serialize every decision about one grant (disconnect, reconnect, revocation) for the rest of the transaction."""
    if ghash:
        # Transaction-local limits also cover the provider round trip if a sender stalls.
        # Never lengthen an existing shorter lock timeout (disconnect has its own bound).
        db.execute(select(func.set_config("lock_timeout", "5000ms", True)).where(
            func.current_setting("lock_timeout") == "0"))
        db.execute(select(func.set_config("idle_in_transaction_session_timeout", "90000ms", True)).where(
            func.current_setting("idle_in_transaction_session_timeout") == "0"))
        db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"nadia-grant:{ghash}"))))


def active_users(db: Session, subject: str, *, workspace_id: str) -> tuple[int, int]:
    """Active connections that use ``subject`` as their provider identity: (in this workspace, in other workspaces).

    Reads ids and statuses only, across workspaces (the documented tenant opt-out); the second number is never shown
    with any detail. Over-inclusive on purpose: the same id in any credential table counts."""
    opts = {CROSS_WORKSPACE_OPTION: True}
    pages = FacebookPage.__table__
    business = FacebookBusinessConnection.__table__
    ig = InstagramConnection.__table__
    queries = [
        select(pages.c.workspace_id).where(pages.c.provider_user_id == subject, pages.c.status != "disconnected",
                                           pages.c.token_ciphertext.is_not(None)),
        select(business.c.workspace_id).where(business.c.provider_user_id == subject, business.c.status != "disconnected"),
        select(ig.c.workspace_id).where((ig.c.provider_user_id == subject) | (ig.c.app_scoped_user_id == subject),
                                        ig.c.status != "disconnected"),
    ]
    same = other = 0
    for q in queries:
        for (ws,) in db.execute(q, execution_options=opts):
            if ws == workspace_id:
                same += 1
            else:
                other += 1
    return same, other


# ------------------------------------------------------------------------------------------------ plan
@dataclass
class Plan:
    connection_kind: str
    connection_id: str
    label: str
    workspace_id: str
    contract: Contract
    subject: str | None = None
    grant_hash: str | None = None
    generation: int | None = None
    decision: str = "not_supported"
    reason: str | None = None
    shared_in_workspace: int = 0
    shared: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def automated(self) -> bool:
        return self.decision == "pending"


def load_connection(db: Session, kind: str, connection_id: str, *, lock: bool = False):
    if kind == "facebook_page":
        row = db.get(FacebookPage, connection_id, with_for_update=lock, populate_existing=lock)
    elif kind == "instagram":
        row = db.get(InstagramConnection, connection_id, with_for_update=lock, populate_existing=lock)
    elif kind == "facebook_business":
        stmt = select(FacebookBusinessConnection).where(FacebookBusinessConnection.workspace_id == connection_id)
        row = db.scalar(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)
    else:
        raise UnprocessableError("Unknown connection kind.", details={"field": "kind"})
    if row is None:
        raise NotFoundError("Connection", connection_id)
    return row


def _label(kind: str, row) -> str:
    if kind == "facebook_page":
        return row.name or "Facebook Page"
    if kind == "instagram":
        return f"@{row.username}" if row.username else "Instagram account"
    return "Facebook business connection"


def plan_for(db: Session, settings: Settings, kind: str, row, *, workspace_id: str) -> Plan:
    """Which contract applies to this connection and what a revocation would do now (no lock, no Meta call)."""
    from app.services.facebook import business

    connection_id = row.id if kind != "facebook_business" else row.workspace_id
    if kind == "facebook_page":
        biz = business.connection(db, workspace_id)
        if biz is not None and biz.page_id == row.page_id and biz.status != "disconnected":
            contract = CONTRACTS["business_integration"]
        elif row.provider_user_id:
            contract = CONTRACTS["facebook_user_permissions"]
        else:
            contract = CONTRACTS["unknown_identity"]
    elif kind == "instagram":
        contract = CONTRACTS[{"unified": "business_integration", "instagram_login": "instagram_login"}.get(row.auth_mode or "",
                                                                                                          "unknown_identity")]
    else:
        contract = CONTRACTS["business_integration"]
    plan = Plan(kind, connection_id, _label(kind, row), workspace_id, contract, generation=getattr(row, "credential_generation", None))
    if not contract.automated:
        subject = getattr(row, "provider_user_id", None)
        if subject:
            same, other = active_users(db, subject, workspace_id=workspace_id)
            plan.shared_in_workspace = max(0, same - 1)
            plan.shared = bool(plan.shared_in_workspace or other)
            if plan.shared:
                plan.decision, plan.reason = "skipped_shared", "grant_in_use"
                return plan
        plan.decision = "skipped_unverified" if contract.key == "unknown_identity" else "not_supported"
        plan.reason = contract.key
        return plan
    plan.subject = str(row.provider_user_id)
    if not plan.subject.isascii() or not plan.subject.isdigit():
        plan.decision, plan.reason = "skipped_unverified", "invalid_identity"
        return plan
    plan.grant_hash = grant_hash(settings.facebook_app_id, plan.subject)
    if plan.grant_hash is None:
        plan.decision, plan.reason = "skipped_unverified", "app_identity_missing"
        return plan
    same, other = active_users(db, plan.subject, workspace_id=workspace_id)
    if kind == "facebook_page" and row.status != "disconnected" and row.token_ciphertext is not None:
        same -= 1  # the connection being disconnected
    plan.shared_in_workspace, plan.shared = max(same, 0), (same > 0 or other > 0)
    if plan.shared:
        plan.decision, plan.reason = "skipped_shared", "grant_in_use"
    elif is_demo_workspace(db, workspace_id):
        plan.decision, plan.reason = "not_sent", "demo_workspace"
    elif not settings.meta_grant_revocation_enabled or settings.app_env != "test":
        plan.decision, plan.reason = "not_sent", "disabled"
    elif not settings.facebook_app_secret:
        plan.decision, plan.reason = "not_sent", "not_configured"
    elif _open_for_grant(db, plan.grant_hash) is not None:
        plan.decision, plan.reason = "not_sent", "already_requested"
    else:
        plan.decision = "pending"
    return plan


def _open_for_grant(db: Session, ghash: str) -> str | None:
    table = CredentialRevocation.__table__
    rid = db.execute(select(table.c.id).where(table.c.grant_hash == ghash, table.c.state.in_(REVOCATION_OPEN_STATES)),
                     execution_options={CROSS_WORKSPACE_OPTION: True}).scalar()
    return rid


def plan_out(plan: Plan) -> dict[str, Any]:
    return {
        "connection_kind": plan.connection_kind, "connection_id": plan.connection_id, "label": plan.label,
        "contract": plan.contract.key, "automated": plan.contract.automated, "can_revoke": plan.automated,
        "generation": plan.generation,
        "decision": plan.decision, "reason": plan.reason, "manual_steps": plan.contract.manual,
        "shared_in_workspace": plan.shared_in_workspace, "shared": plan.shared, "scope": plan.contract.scope,
        "verification": plan.contract.verified,
    }


# ------------------------------------------------------------------------------------------------ advertising impact
def _ads_kind(db: Session, settings: Settings, kind: str, row, workspace_id: str) -> tuple[str | None, str | None]:
    """The advertising credential this connection backs: ('facebook_business', None) / ('instagram', id) / (None, None)."""
    from app.services.facebook import business

    if kind == "facebook_business":
        return "facebook_business", None
    if kind == "facebook_page":
        biz = business.connection(db, workspace_id)
        return ("facebook_business", None) if biz is not None and biz.page_id == row.page_id and biz.status != "disconnected" else (None, None)
    if kind == "instagram":
        return "instagram", row.id
    return None, None


def ads_impact(db: Session, settings: Settings, kind: str, row, *, workspace_id: str, lock: bool = False) -> dict[str, Any]:
    """Advertising operations and possibly-running ads that depend on this connection's credential (Unit 5 journal).

    Disconnecting stops NADIA from changing these ads; it does **not** stop Meta from delivering them."""
    from app.models.ads import ADS_OPERATION_OPEN_STATES

    from app.services.ads import eligibility

    ads_kind, ig_id = _ads_kind(db, settings, kind, row, workspace_id)
    if ads_kind is None:
        return {"open_operations": [], "running_ads": 0, "running_daily_budget": 0.0, "ads_may_continue": False}

    def uses(draft: AdsStudioDraft | None) -> bool:
        via = ((draft.result or {}).get("publish_via") or {}) if draft is not None else {}
        if not via:
            return True  # Missing attribution cannot rule out exposure.
        if ads_kind == "instagram":
            return draft is None or via.get("instagram_account_id") == ig_id
        return draft is None or bool(via.get("facebook_business"))

    stmt = select(AdsOperation).where(AdsOperation.state.in_(ADS_OPERATION_OPEN_STATES),
                                      AdsOperation.credential_kind == ads_kind).order_by(AdsOperation.id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    ops = [op for op in db.scalars(stmt)
           if uses(db.get(AdsStudioDraft, op.draft_id) if op.draft_id else None)]
    running = {d: b for d, b in eligibility.exposure_by_draft(db).items() if uses(db.get(AdsStudioDraft, d))}
    return {
        "open_operations": [{"id": op.id, "operation": op.operation, "state": op.state, "draft_id": op.draft_id,
                            "provider_ids": op.provider_ids or {}} for op in ops],
        "running_ads": len(running), "running_daily_budget": round(sum(running.values()), 2),
        "ads_may_continue": bool(running) or any(op.operation in ("activate", "resume", "pause", "budget") for op in ops),
        "_ops": ops,
    }


def protect_ad_operations(db: Session, impact: dict[str, Any], plan: Plan) -> None:
    """Keep every open advertising operation, its known ids, history and budget exposure. An ``unknown`` one cannot be
    reconciled any more (read-only reconciliation needs the credential): it goes to a person now, with the reason. The
    Unit 5 manual resolution ("Record what Ads Manager shows") needs no credential and stays available."""
    from app.services.ads import operations

    now = utcnow()
    for op in impact.get("_ops", []):
        operations.add_evidence(op, "disconnect", "credential_disconnected",
                                {"connection_kind": plan.connection_kind, "connection": plan.label}, now=now)
        if op.state == "in_progress":
            # The sender owns the outcome. If it dies, the lease reaper must not use a newer token.
            op.next_reconcile_at = None
        elif op.state == "pending":
            operations.reject(op, "credential_changed", "Credential disconnected", source="disconnect", now=now)
        elif op.state == "unknown":
            operations._needs_person(op, "the credential was disconnected; check Meta Ads Manager and record what it shows", now)
            op.error_class = "credential_disconnected"
        elif op.state == "reconciliation_required":
            op.next_reconcile_at = None


def public_impact(impact: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in impact.items() if not k.startswith("_")}


# ------------------------------------------------------------------------------------------------ preview / record
def preview(db: Session, settings: Settings, kind: str, connection_id: str, *, workspace_id: str) -> dict[str, Any]:
    row = load_connection(db, kind, connection_id)
    if getattr(row, "status", None) == "disconnected":
        raise NotFoundError("Connection", connection_id)
    plan = plan_for(db, settings, kind, row, workspace_id=workspace_id)
    return {"revocation": plan_out(plan), "ads": public_impact(ads_impact(db, settings, kind, row, workspace_id=workspace_id))}


def require_confirmation(impact: dict[str, Any], acknowledged: bool) -> None:
    if (impact["open_operations"] or impact["ads_may_continue"]) and not acknowledged:
        raise DisconnectConfirmationRequired(
            "Ads that use this connection may keep running at Meta, and some advertising changes are not settled. "
            "Confirm that you understand before disconnecting.", details=public_impact(impact))


def lock_for_disconnect(db: Session, settings: Settings, kind: str, connection_id: str) -> str | None:
    """First lock of a disconnect (before any row lock, like the connect callback): the grant this connection uses."""
    if kind != "facebook_page":
        return None
    row = db.get(FacebookPage, connection_id)
    ghash = grant_hash(settings.facebook_app_id, row.provider_user_id) if row is not None else None
    lock_grant(db, ghash)
    return ghash


def decide(db: Session, settings: Settings, kind: str, row, *, workspace_id: str, locked_grant: str | None,
           revoke: bool, acknowledge_ads: bool) -> tuple[Plan, dict[str, Any]]:
    """Before the local disconnect, with the rows locked: the grant decision and the advertising guard."""
    plan = plan_for(db, settings, kind, row, workspace_id=workspace_id)
    if revoke and plan.grant_hash != locked_grant:
        raise RevocationNotAllowed("Authorization changed. Preview again.", details={"reason": "identity_changed"})
    if plan.grant_hash is not None and plan.grant_hash != locked_grant:
        # The connection's grant changed between the unlocked read and the lock (a concurrent reconnect).
        plan.decision, plan.reason = "skipped_unverified", "identity_changed"
    impact = ads_impact(db, settings, kind, row, workspace_id=workspace_id, lock=True)
    require_confirmation(impact, acknowledge_ads)
    protect_ad_operations(db, impact, plan)
    return plan, impact


def run_after_commit(db: Session, settings: Settings, rev: CredentialRevocation | None, *, transport=None) -> CredentialRevocation | None:
    """Send the removal once the local disconnect is durable. A failure here never restores local access."""
    if rev is None or rev.state != "pending":
        return rev
    try:
        return execute(db, settings, rev.id, transport=transport)
    except Exception:  # noqa: BLE001 — the disconnect already committed; the reaper turns a stuck row into not_sent/unknown
        logger.error("grant revocation %s could not run", rev.id)
        db.rollback()
        return db.get(CredentialRevocation, rev.id)


def new_id() -> str:
    return f"crv_{secrets.token_hex(12)}"


def record(db: Session, settings: Settings, plan: Plan, *, requested: bool, member_id: str | None) -> CredentialRevocation:
    """Record the disconnect and the decision about the grant, in the local-disconnect transaction (under the grant lock)."""
    state = plan.decision
    if state in ("pending", "not_sent") and not requested:
        state = "local_only"
    row = CredentialRevocation(
        id=new_id(), workspace_id=plan.workspace_id, connection_kind=plan.connection_kind, connection_id=plan.connection_id,
        connection_label=plan.label[:200], contract=plan.contract.key, grant_hash=plan.grant_hash,
        subject=plan.subject if state == "pending" else None, state=state,
        reason=plan.reason if state != "local_only" else "not_requested", requested=requested,
        credential_generation=plan.generation, attempts=0, requested_by_member_id=member_id,
        evidence=[_ev("disconnect", "local_access_removed", {"contract": plan.contract.key, "decision": plan.decision,
                                                              "shared": plan.shared, "requested": requested})],
    )
    db.add(row)
    db.flush()
    _audit(db, row, "Meta access: disconnect recorded",
           f"{row.connection_label} was disconnected in NADIA. Access at Meta: {state.replace('_', ' ')}.")
    return row


def _ev(source: str, result: str, detail: Any = None) -> dict[str, Any]:
    return {"at": utcnow().isoformat(timespec="seconds"), "source": source, "result": result, **({"detail": detail} if detail else {})}


# ------------------------------------------------------------------------------------------------ provider client
class Outcome:
    CONFIRMED, FAILED, UNKNOWN, NOT_SENT = "confirmed", "failed", "unknown", "not_sent"


@dataclass
class SendResult:
    outcome: str
    error_class: str | None = None
    message: str | None = None
    http_status: int | None = None


class RevocationClient:
    """The one documented revocation call. One attempt, bounded, never retried; tokens never logged or returned."""

    def __init__(self, settings: Settings, *, transport=None) -> None:
        self._settings = settings
        # No live DELETE before staging approval and a provider completion contract.
        self._mock = isinstance(transport, httpx.MockTransport) and settings.app_env == "test"
        self._version = settings.facebook_graph_api_version
        self._http = httpx.Client(timeout=settings.meta_grant_revocation_timeout_seconds, transport=transport, trust_env=False)

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self._http.close()

    def _app_token(self) -> str:
        secret = self._settings.facebook_app_secret.get_secret_value() if self._settings.facebook_app_secret else ""
        return f"{self._settings.facebook_app_id}|{secret}"

    def revoke(self, subject: str) -> SendResult:
        from app.services.demo_policy import READ_ONLY_MESSAGE, integration_read_only

        if integration_read_only():  # Wave 0 B5: reported as not sent, so the local disconnect still completes
            return SendResult(Outcome.NOT_SENT, "integration_read_only", READ_ONLY_MESSAGE)
        assert_provider_write("facebook.revoke_grant")  # DEMO-2 provider boundary
        if (not self._mock or not self._settings.meta_grant_revocation_enabled
                or not self._settings.facebook_app_secret or not self._settings.facebook_app_id):
            return SendResult(Outcome.NOT_SENT, "disabled", "Removal is unavailable.")
        if not subject.isascii() or not subject.isdigit():
            return SendResult(Outcome.NOT_SENT, "invalid_subject", "The stored Meta user id is not valid.")
        url = f"{GRAPH_HOST}/{self._version}/{subject}/permissions"
        try:
            response = self._http.request("DELETE", url, headers={"Authorization": "Bearer " + self._app_token()})
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:  # never reached Meta
            logger.warning("grant revocation not sent: %s", exc.__class__.__name__)
            return SendResult(Outcome.NOT_SENT, "network_not_sent", "NADIA could not reach Meta; nothing was sent.")
        except httpx.HTTPError as exc:  # sent (or possibly sent) without an answer
            logger.warning("grant revocation outcome unknown: %s", exc.__class__.__name__)
            return SendResult(Outcome.UNKNOWN, "no_answer", "Meta did not answer; NADIA cannot tell whether access was removed.")
        return classify(response)

    def read_permissions(self, subject: str) -> list[dict] | None:
        """An empty page is inconclusive. Only synthetic permission reads are enabled in Unit 6."""
        if not self._mock or not subject.isascii() or not subject.isdigit():
            return None
        url = f"{GRAPH_HOST}/{self._version}/{subject}/permissions"
        try:
            response = self._http.get(url, headers={"Authorization": "Bearer " + self._app_token()})
        except httpx.HTTPError:
            return None
        if not response.is_success:
            return None
        try:
            body = response.json()
        except ValueError:
            return None
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, list) else None


def classify(response: httpx.Response) -> SendResult:
    status = response.status_code
    body: Any
    try:
        body = response.json()
    except ValueError:
        body = None
    if 200 <= status < 300:
        if body is True or (isinstance(body, dict) and body.get("success") is True and "error" not in body):
            return SendResult(Outcome.CONFIRMED, http_status=status)
        return SendResult(Outcome.UNKNOWN, "bad_response", "Meta answered, but not with the documented success response.", status)
    if status >= 500 or status < 400 or status == 408:
        return SendResult(Outcome.UNKNOWN, "provider_unavailable", "Meta reported a server error; the outcome is unknown.", status)
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    if not isinstance(code, int):
        return SendResult(Outcome.UNKNOWN, "bad_response", "Meta did not return a recognizable refusal.", status)
    error_class = {190: "app_token_invalid", 102: "session_invalid", 200: "permission_denied", 613: "rate_limited",
                   100: "invalid_parameter", 4: "rate_limited", 17: "rate_limited"}.get(code, f"http_{status}")
    return SendResult(Outcome.FAILED, error_class, f"Meta refused the removal ({error_class}). Access at Meta remains.", status)


# ------------------------------------------------------------------------------------------------ execute
def execute(db: Session, settings: Settings, revocation_id: str, *, transport=None) -> CredentialRevocation:
    """Send a ``pending`` revocation (after the local disconnect committed). See the module docstring for the fencing."""
    rev = db.get(CredentialRevocation, revocation_id)
    if rev is None:
        raise NotFoundError("Revocation", revocation_id)
    if rev.state != "pending" or not rev.grant_hash:
        return rev
    workspace_id = rev.workspace_id
    lock_grant(db, rev.grant_hash)
    rev = db.get(CredentialRevocation, revocation_id, with_for_update=True, populate_existing=True)
    if rev is None or rev.state != "pending":
        db.commit()
        return rev
    stop = _recheck(db, settings, rev)
    if stop is not None:
        _finish(rev, "not_sent" if stop != "grant_in_use" else "skipped_shared", reason=stop)
        rev.evidence = [*(rev.evidence or []), _ev("nadia", "not_sent", {"reason": stop})]
        _audit(db, rev, "Meta access: removal not sent", f"Removing NADIA's access at Meta for {rev.connection_label} was not sent ({stop}).")
        db.commit()
        return rev
    now = utcnow()
    rev.state, rev.attempts = "in_progress", (rev.attempts or 0) + 1
    rev.attempt_started_at, rev.lease_expires_at, rev.attempt_finished_at = now, now + LEASE, None
    rev.evidence = [*(rev.evidence or []), _ev("nadia", "sending", {"attempt": rev.attempts})]
    subject = rev.subject or ""
    db.commit()  # the intent is durable (and blocks reconnects of this grant) before anything is sent
    # Reacquire the transaction lock after commit. Hold through transmission so an expired
    # sender can never race recovery, manual resolution or a new OAuth authorization.
    lock_grant(db, grant_hash(settings.facebook_app_id, subject))
    rev = _get(db, revocation_id, lock=True)
    if rev.state != "in_progress" or rev.attempt_started_at != now or rev.lease_expires_at <= utcnow():
        db.commit()
        return rev
    stop = _recheck(db, settings, rev)
    if stop:
        _finish(rev, "not_sent", reason=stop)
        _audit(db, rev, "Meta removal cancelled", "Credential or authorization changed before transmission.")
        db.commit()
        return rev
    try:
        with provider_writes(db, workspace_id, "facebook.revoke_grant"), RevocationClient(settings, transport=transport) as client:
            result = client.revoke(subject)
    except ConflictError as exc:  # refused at the provider boundary (demo / unscoped)
        result = SendResult(Outcome.NOT_SENT, getattr(exc, "code", "refused"), "NADIA refused to send this change to Meta.")
    rev = db.get(CredentialRevocation, revocation_id, with_for_update=True, populate_existing=True)
    _apply(db, rev, result)
    db.commit()
    return rev


def _recheck(db: Session, settings: Settings, rev: CredentialRevocation) -> str | None:
    if not rev.requested_by_member_id and any(e.get("source") == "disconnect" for e in rev.evidence or []):
        return "permission_changed"
    if rev.requested_by_member_id:
        from app.models import TeamMember
        from app.services.permissions import has_permission

        actor = db.get(TeamMember, rev.requested_by_member_id, populate_existing=True, with_for_update={"read": True})
        if not actor or actor.status != "active" or not has_permission(actor.access.value, "accounts:manage"):
            return "permission_changed"
    if rev.contract != "facebook_user_permissions" or rev.connection_kind != "facebook_page":
        return "unsupported_contract"
    if is_demo_workspace(db, rev.workspace_id):
        return "demo_workspace"
    page = db.get(FacebookPage, rev.connection_id, populate_existing=True)
    if (page is None or page.status != "disconnected" or page.token_ciphertext is not None
            or page.credential_generation != rev.credential_generation):
        return "credential_changed"
    if not settings.meta_grant_revocation_enabled or settings.app_env != "test":
        return "disabled"
    if not settings.facebook_app_secret or not settings.facebook_app_id:
        return "not_configured"
    if grant_hash(settings.facebook_app_id, rev.subject) != rev.grant_hash:
        return "app_identity_changed"
    same, other = active_users(db, rev.subject or "", workspace_id=rev.workspace_id)
    if same or other:
        return "grant_in_use"  # reconnected (or connected elsewhere) since the disconnect: never revoke a newer grant
    return None


def _apply(db: Session, rev: CredentialRevocation, result: SendResult) -> None:
    rev.attempt_finished_at, rev.lease_expires_at = utcnow(), None
    rev.error_class, rev.error_message = result.error_class, result.message
    detail = {"http_status": result.http_status, "error_class": result.error_class}
    if result.outcome == Outcome.CONFIRMED:
        _finish(rev, "confirmed", reason=None)
        rev.evidence = [*(rev.evidence or []), _ev("provider_response", "confirmed", detail)]
        _audit(db, rev, "Meta access removed", f"Meta confirmed that NADIA's access for {rev.connection_label} was removed.")
    elif result.outcome == Outcome.FAILED:
        rev.state = "failed"
        rev.evidence = [*(rev.evidence or []), _ev("provider_response", "failed", detail)]
        _audit(db, rev, "Meta access: removal refused", f"Meta refused to remove NADIA's access for {rev.connection_label}; "
                                                         "access at Meta remains. Remove it manually.")
    elif result.outcome == Outcome.NOT_SENT:
        rev.state, rev.reason = "not_sent", result.error_class
        rev.evidence = [*(rev.evidence or []), _ev("nadia", "not_sent", detail)]
        _audit(db, rev, "Meta access: removal not sent", f"Removing NADIA's access at Meta for {rev.connection_label} was not sent.")
    else:
        rev.state = "unknown"
        rev.evidence = [*(rev.evidence or []), _ev("provider_response", "unknown", detail)]
        _audit(db, rev, "Meta access: removal unconfirmed", f"Meta did not confirm removing NADIA's access for {rev.connection_label}. "
                                                             "NADIA will not resend it automatically.")


def _finish(rev: CredentialRevocation, state: str, *, reason: str | None) -> None:
    rev.state, rev.reason = state, reason
    rev.lease_expires_at = None
    if state in ("confirmed", "skipped_shared", "manually_resolved"):
        rev.subject = None  # data minimisation: the app-scoped id is no longer needed
        rev.resolved_at = utcnow()


# ------------------------------------------------------------------------------------------------ follow-up actions
def _get(db: Session, revocation_id: str, *, lock: bool = False) -> CredentialRevocation:
    rev = db.get(CredentialRevocation, revocation_id, with_for_update=lock, populate_existing=lock)
    if rev is None:
        raise NotFoundError("Revocation", revocation_id)
    return rev


def check(db: Session, settings: Settings, revocation_id: str, *, transport=None) -> CredentialRevocation:
    """Read-only check of an ``unknown`` revocation. Never infer removal from an empty list."""
    lock_grant(db, _get(db, revocation_id).grant_hash)
    rev = _get(db, revocation_id, lock=True)
    if rev.state != "unknown" or not rev.subject:
        raise RevocationNotAllowed("Only a removal whose outcome is unknown can be checked.", details={"state": rev.state})
    if is_demo_workspace(db, rev.workspace_id):
        raise RevocationNotAllowed("Demonstration workspaces never contact Meta.", details={"reason": "demo_workspace"})
    if _recheck(db, settings, rev):
        raise RevocationNotAllowed("Cannot verify this authorization.", details={"state": rev.state})
    with RevocationClient(settings, transport=transport) as client:
        data = client.read_permissions(rev.subject)
    # An empty permission page by itself cannot prove an entire grant was removed.
    rev.evidence = [*(rev.evidence or []), _ev("provider_read", "inconclusive", {"permissions": len(data) if data is not None else None})]
    _audit(db, rev, "Meta removal check", "Provider check did not establish removal.")
    db.flush()
    return rev


def retry(db: Session, settings: Settings, revocation_id: str, *, member_id: str, confirm: bool, transport=None) -> CredentialRevocation:
    """An Owner/Admin sends again a removal that failed or was not sent — only if the grant is still unused."""
    if not confirm:
        raise UnprocessableError("Confirm that NADIA should ask Meta again to remove its access.", details={"field": "confirm"})
    rev = _get(db, revocation_id)
    if rev.state not in ("failed", "not_sent") or not rev.subject or not rev.grant_hash:
        raise RevocationNotAllowed("This removal cannot be sent again.", details={"state": rev.state})
    lock_grant(db, rev.grant_hash)
    rev = _get(db, revocation_id, lock=True)
    if rev.state not in ("failed", "not_sent") or not rev.subject:
        raise RevocationNotAllowed("Removal state changed.", details={"state": rev.state})
    other = _open_for_grant(db, rev.grant_hash)
    if other is not None and other != rev.id:
        raise RevocationNotAllowed("Another removal of this access is already open.", details={"reason": "already_requested"})
    stop = _recheck(db, settings, rev)
    if stop is not None:
        raise RevocationNotAllowed("NADIA will not send this removal now.", details={"reason": stop})
    rev.requested_by_member_id = member_id
    rev.state, rev.reason, rev.requested = "pending", None, True
    rev.evidence = [*(rev.evidence or []), _ev("person", "retry_requested", {"member_id": member_id})]
    db.flush()
    return execute(db, settings, revocation_id, transport=transport)


def resolve_manually(db: Session, revocation_id: str, *, member_id: str, member_name: str, statement: str, confirm: bool) -> CredentialRevocation:
    """A person records that they removed NADIA at Meta themselves. Human evidence, never shown as Meta's."""
    if not confirm:
        raise UnprocessableError("Confirm what you checked at Meta.", details={"field": "confirm"})
    # Persist an attestation, never free-form text (which could include passwords or tokens).
    text_ = "Removed in provider settings"
    if len(statement.strip()) < 10:
        raise UnprocessableError("Describe where you removed NADIA at Meta (at least 10 characters).", details={"field": "statement"})
    lock_grant(db, _get(db, revocation_id).grant_hash)
    rev = _get(db, revocation_id, lock=True)
    if rev.subject and any(active_users(db, rev.subject, workspace_id=rev.workspace_id)):
        raise RevocationNotAllowed("An active connection uses this grant.", details={"reason": "grant_in_use"})
    if rev.resolution or rev.state in ("confirmed", "manually_resolved", "pending", "in_progress", "skipped_shared"):
        raise RevocationNotAllowed("This removal cannot be recorded by a person.", details={"state": rev.state})
    rev.resolution = {"kind": "human", "statement": text_[:500], "by": member_name, "member_id": member_id,
                      "at": utcnow().isoformat(timespec="seconds"), "previous_state": rev.state}
    rev.evidence = [*(rev.evidence or []), _ev("person", "removed_at_meta", {"member_id": member_id})]
    # Human observation cannot settle a remote request that might still be queued.
    # Keep its partial unique index entry, reconnect fence and downgrade protection.
    if rev.state != "unknown":
        _finish(rev, "manually_resolved", reason=None)
    _audit(db, rev, "Meta access removal recorded by a person",
           f"{member_name} recorded removing NADIA's access at Meta for {rev.connection_label}. Not a confirmation from Meta.")
    db.flush()
    return rev


def reap_expired(session_factory, *, now: datetime | None = None, limit: int = 50) -> int:
    """Recover removals whose sender died.

    * ``in_progress`` past its lease: the request may have reached Meta → ``unknown`` (never resent);
    * ``pending`` older than the lease: ``in_progress`` was never committed, so nothing was sent → ``not_sent``
      (``interrupted``); an Owner/Admin may send it again."""
    now = now or utcnow()
    done = 0
    table = CredentialRevocation.__table__
    with session_factory() as db:
        rows = db.execute(select(table.c.id, table.c.workspace_id).where(
            ((table.c.state == "in_progress") & (table.c.lease_expires_at < now))
            | ((table.c.state == "pending") & (table.c.created_at < now - LEASE))).limit(limit),
            execution_options={CROSS_WORKSPACE_OPTION: True}).all()
    for rid, ws in rows:
        with session_factory() as db:
            bind_workspace(db, ws)
            rev = db.get(CredentialRevocation, rid, with_for_update={"skip_locked": True})
            if rev is None:
                continue
            if rev.state == "in_progress" and rev.lease_expires_at is not None and rev.lease_expires_at < now:
                rev.state, rev.lease_expires_at, rev.error_class = "unknown", None, "interrupted"
                rev.error_message = "NADIA stopped while asking Meta; the outcome is unknown and will not be resent automatically."
                rev.evidence = [*(rev.evidence or []), _ev("reaper", "unknown")]
            elif rev.state == "pending" and rev.created_at < now - LEASE:
                rev.state, rev.reason, rev.error_class = "not_sent", "interrupted", "interrupted"
                rev.error_message = "NADIA stopped before asking Meta; nothing was sent."
                rev.evidence = [*(rev.evidence or []), _ev("reaper", "not_sent")]
            else:
                continue
            _audit(db, rev, "Recovered interrupted grant removal", "An interrupted removal was recovered without resending.")
            db.commit()
            done += 1
    return done


def blocks_reconnect(db: Session, ghash: str | None, attempt_at: datetime | None) -> str | None:
    """Called by the Facebook connect callback under :func:`lock_grant` before storing tokens of this grant.

    * an open removal (pending, sending or unknown) could still execute and would revoke the new grant → refuse;
    * a removal sent after this authorization started may already have invalidated the token just obtained → refuse.
    """
    if not ghash:
        return None
    table = CredentialRevocation.__table__
    rows = db.execute(select(table.c.state, func.coalesce(table.c.resolved_at, table.c.attempt_finished_at, table.c.attempt_started_at)).where(table.c.grant_hash == ghash,
                                                                              table.c.state.in_((*REVOCATION_OPEN_STATES, "confirmed", "manually_resolved"))),
                      execution_options={CROSS_WORKSPACE_OPTION: True}).all()
    for state, sent_at in rows:
        if state in REVOCATION_OPEN_STATES:
            return "grant_revocation_unresolved"
        if sent_at is not None and (attempt_at is None or sent_at >= attempt_at):
            return "grant_revoked"
    return None


# ------------------------------------------------------------------------------------------------ output / audit
def revocation_out(rev: CredentialRevocation) -> dict[str, Any]:
    contract = CONTRACTS.get(rev.contract)
    return {
        "id": rev.id, "connection_kind": rev.connection_kind, "connection_id": rev.connection_id, "label": rev.connection_label,
        "contract": rev.contract, "state": rev.state, "reason": rev.reason, "requested": rev.requested,
        "manual_steps": contract.manual if contract else "unknown",
        "manual_required": rev.state not in ("confirmed", "manually_resolved", "skipped_shared", "pending", "in_progress"),
        "evidence_kind": "provider" if rev.state == "confirmed" else ("human" if rev.resolution else None),
        "attempts": rev.attempts or 0, "error_class": rev.error_class, "error_message": rev.error_message,
        "can_check": rev.state == "unknown" and bool(rev.subject),
        "can_retry": rev.state in ("failed", "not_sent") and bool(rev.subject) and rev.reason not in ("demo_workspace",),
        "can_record": not rev.resolution and rev.state not in ("confirmed", "manually_resolved", "pending", "in_progress", "skipped_shared"),
        "resolution": {k: v for k, v in (rev.resolution or {}).items() if k != "member_id"} or None,
        "evidence": [{k: v for k, v in e.items() if k != "detail" or not isinstance(v, dict) or "member_id" not in v}
                     for e in (rev.evidence or [])][-10:],
        "created_at": rev.created_at.isoformat(timespec="seconds") if rev.created_at else None,
        "attempt_started_at": rev.attempt_started_at.isoformat(timespec="seconds") if rev.attempt_started_at else None,
        "attempt_finished_at": rev.attempt_finished_at.isoformat(timespec="seconds") if rev.attempt_finished_at else None,
    }


def list_revocations(db: Session, *, limit: int = 50) -> list[CredentialRevocation]:
    # History limits must never hide the only way to resolve a blocked grant.
    journal = select(CredentialRevocation).order_by(CredentialRevocation.created_at.desc(), CredentialRevocation.id.desc())
    opened = CredentialRevocation.state.in_(REVOCATION_OPEN_STATES)
    return [*db.scalars(journal.where(opened)), *db.scalars(journal.where(~opened).limit(limit))]


def _audit(db: Session, rev: CredentialRevocation, title: str, summary: str) -> None:
    """Audited as the signed-in member's change. Without a member (background recovery) the journal's own evidence is
    the record: no system actor row is created at run time (global rows would outlive the workspace and tests)."""
    from app.services.audit import record_user_change
    from app.services.common import AUTH_KEY

    if rev.state in ("unknown", "failed"):
        from app.services.notifications import Event, notify

        notify(db, Event(event_type="connection.grant_unresolved", key=f"grant:{rev.id}:{rev.state}",
                         category="account", severity="urgent", title="Check Meta access",
                         body="NADIA disconnected locally. Removal of Meta access has not been confirmed.",
                         href="/accounts", action_label="Accounts", entity_type="credential_revocation",
                         entity_id=rev.id, icon="link_off"), permission="accounts:manage", email=False)
    if db.info.get(AUTH_KEY) is None:
        logger.info("revocation %s: %s (%s)", rev.id, title, rev.state)
        return
    payload = {"type": "META_GRANT_REVOCATION", "revocationId": rev.id, "connectionKind": rev.connection_kind,
               "contract": rev.contract, "state": rev.state, "reason": rev.reason, "grant": (rev.grant_hash or "")[:12] or None}
    record_user_change(db, category="data_sync", kind="Integration", icon="link_off", title=title, summary=summary,
                       target_label=rev.connection_label, target_to="/accounts", module="Accounts", payload=payload)


def deauthorized(db: Session, settings: Settings, subject: str, kind: str, row) -> None:
    """A verified, inbound provider event. The callback holds the credential row lock.

    Preserve any ambiguous outbound request as an independent fence. A callback
    does not prove that an earlier timed-out DELETE can no longer arrive.
    """
    cid = row.workspace_id if kind == "facebook_business" else row.id
    generation = row.credential_generation
    contract = ("business_integration" if kind == "facebook_business" or getattr(row, "auth_mode", None) == "unified"
                else "instagram_login" if kind == "instagram" else "facebook_user_permissions")
    app_id = settings.instagram_app_id if kind == "instagram" else settings.facebook_app_id
    prior = db.scalar(select(CredentialRevocation).where(
        CredentialRevocation.workspace_id == row.workspace_id, CredentialRevocation.connection_kind == kind,
        CredentialRevocation.connection_id == cid, CredentialRevocation.reason == "deauthorization_callback",
    ).order_by(CredentialRevocation.created_at.desc()).limit(1))
    if prior is not None and (row.credential_attempt_at is None or prior.created_at >= row.credential_attempt_at):
        return
    now = utcnow()
    db.add(CredentialRevocation(
        id=new_id(), workspace_id=row.workspace_id, connection_kind=kind, connection_id=cid,
        connection_label=_label(kind, row)[:200], contract=contract, state="confirmed", requested=False,
        grant_hash=grant_hash(app_id, subject) if kind != "instagram" else None,
        reason="deauthorization_callback", resolved_at=now, created_at=now, credential_generation=generation,
        evidence=[_ev("signed_callback", "confirmed")],
    ))
