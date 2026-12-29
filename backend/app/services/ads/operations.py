"""Advertising operation journal (Unit 5: P0-2, ADS-R).

Every advertising mutation NADIA sends to Meta (publish, activate, pause, resume, budget, rename, edit, copy) is recorded here
**before** it is sent, and its outcome afterwards. The journal is what makes an uncertain outcome safe:

* **Uniqueness.** One open operation per target (``target_key``: a draft's object tree, or one synced Meta ad /
  campaign) — enforced by a partial unique index, so repeated clicks, concurrent requests, duplicate worker or agent
  deliveries are refused (``409 operation_in_progress``), and nothing else can be sent for a target whose last outcome
  is unknown (``409 operation_unresolved``).
* **Idempotency keys.** A client (or an agent action) names its intent with a key. The same key with the same request
  returns the recorded outcome without sending anything again; the same key with a different request is refused
  (``422 idempotency_key_reused``). Meta's Marketing API documents no idempotency key for these calls, so NADIA does not
  pretend to send one: uniqueness is enforced locally.
* **Ambiguity is never retried.** A write that was sent but not confirmed (timeout, dropped connection, 5xx, a worker
  that died mid-call) is ``unknown``. It is never resent automatically, never reported as success or failure, and blocks
  further writes, activation and budget increases on that target until it is reconciled.
* **Reconciliation** (:func:`reconcile`) only *reads* from Meta (a read-only client refuses any write): status / budget /
  name read-back of objects whose ids NADIA knows, and, for a publish, a lookup of the object carrying the operation's
  reference (``provider_ref``) under its parent. Insufficient evidence (nothing found, several found, lookups
  unavailable, a changed credential) never decides the outcome: the operation stays ``unknown`` and, after
  ``RECONCILE_MAX_AUTO_ATTEMPTS``, becomes ``reconciliation_required`` for a person. Only a read-back of the requested
  value confirms automatically. A read-back of the *previous* value (or of a partial change) is never treated as proof
  that the write did not apply — Meta documents no deadline after which an accepted write can no longer take effect —
  so after ``RECONCILE_SETTLE`` it is escalated to ``reconciliation_required`` and the target stays blocked.
* **Manual resolution** (:func:`resolve_manually`): an Owner/Admin records what they verified in Ads Manager, with a
  statement and an explicit confirmation. It is audited and always shown as "resolved by a person", never as a Meta
  confirmation.

States: see ``app.models.ads`` (``ADS_OPERATION_STATES``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ApiError, ConflictError, NotFoundError, UnprocessableError
from app.core.request_context import current_audit_context
from app.models import AdsOperation, AdsStudioDraft
from app.models.ads import ADS_OPERATION_OPEN_STATES, ADS_OPERATION_UNRESOLVED_STATES
from app.services.common import utcnow

logger = logging.getLogger("nadia.ads.operations")

LEASE = timedelta(minutes=10)              # longer than any bounded publish (Meta timeout 20 s per call, no write retries)
RECONCILE_MIN_AGE = timedelta(seconds=60)  # reads right after an ambiguous write prove little
RECONCILE_SETTLE = timedelta(minutes=10)   # before this, "still the previous value" is not even escalated to a person
RECONCILE_BACKOFF = (timedelta(minutes=2), timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=30), timedelta(hours=1))
RECONCILE_MAX_AUTO_ATTEMPTS = 5

STATUS_TARGET = {"activate": "ACTIVE", "resume": "ACTIVE", "pause": "PAUSED"}
PUBLISH_STEPS = ("lead_form_id", "campaign_id", "ad_set_id", "image_hash", "creative_id", "ad_id")


class OperationInProgress(ConflictError):
    code = "operation_in_progress"


class OperationUnresolved(ConflictError):
    code = "operation_unresolved"


class IdempotencyKeyReused(UnprocessableError):
    code = "idempotency_key_reused"


class OperationNotResolvable(ConflictError):
    code = "operation_not_resolvable"


# ------------------------------------------------------------------------------------------------ helpers
def now_iso(now: datetime | None = None) -> str:
    return (now or utcnow()).isoformat(timespec="seconds")


def fingerprint(operation: str, target_key: str, request: dict[str, Any]) -> str:
    """Hash of the safe request (operation, target, parameters). Never contains a token."""
    canonical = json.dumps({"operation": operation, "target": target_key, "request": request}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def draft_target(draft_id: str) -> str:
    return f"draft:{draft_id}"


def open_operation(db: Session, target_key: str, *, lock: bool = False) -> AdsOperation | None:
    query = select(AdsOperation).where(AdsOperation.target_key == target_key, AdsOperation.state.in_(ADS_OPERATION_OPEN_STATES))
    if lock:
        query = query.with_for_update()
    return db.scalar(query.limit(1))


def _blocked(op: AdsOperation) -> ConflictError:
    if op.state in ADS_OPERATION_UNRESOLVED_STATES:
        return OperationUnresolved(
            "Meta has not confirmed an earlier change to this ad, so NADIA will not send anything else for it until that outcome is "
            "known. Use 'Check with Meta', or ask an Owner or Admin to record what Meta Ads Manager shows.",
            details={"operationId": op.id, "operation": op.operation, "state": op.state})
    return OperationInProgress("Another change to this ad is being sent to Meta right now. Wait for it to finish.",
                               details={"operationId": op.id, "operation": op.operation, "state": op.state})


def ensure_no_open(db: Session, target_key: str) -> None:
    if (op := open_operation(db, target_key)) is not None:
        raise _blocked(op)


@dataclass
class Begun:
    op: AdsOperation
    replay: bool  # the idempotency key named an operation that already exists: nothing is sent again


def intent_fingerprint(target_key: str, intent: dict[str, Any]) -> str:
    """What the client asked for (never derived state such as the ad's current status), so an identical retry matches."""
    return fingerprint("intent", target_key, intent)


def begin(db: Session, *, workspace_id: str, operation: str, target_key: str, draft_id: str | None, request: dict[str, Any],
          idempotency_key: str | None, member_id: str | None, initiated_by: str = "member", agent_action_id: str | None = None,
          credential: dict[str, Any] | None = None, intent: dict[str, Any] | None = None, now: datetime | None = None) -> Begun:
    """Record an operation (``pending``) before anything is sent. The caller commits it before the first Meta call."""
    now = now or utcnow()
    key = (idempotency_key or "").strip()[:128] or f"auto:{secrets.token_hex(12)}"
    fp = intent_fingerprint(target_key, intent) if intent is not None else fingerprint(operation, target_key, request)
    if idempotency_key:
        existing = db.scalar(select(AdsOperation).where(AdsOperation.idempotency_key == key))
        if existing is not None:
            return Begun(_replayed(existing, fp), True)
    ensure_no_open(db, target_key)
    op_id = f"aop_{secrets.token_hex(10)}"
    context = current_audit_context()
    cred = credential or {}
    op = AdsOperation(
        id=op_id, workspace_id=workspace_id, draft_id=draft_id, target_key=target_key, operation=operation, state="pending",
        initiated_by=initiated_by, initiated_by_member_id=member_id, agent_action_id=agent_action_id,
        credential_kind=cred.get("kind"), credential_generation=cred.get("generation"), ad_account_id=cred.get("ad_account_id"),
        idempotency_key=key, request_fingerprint=fp, request=request, provider_ref=f"N{op_id[4:14]}", provider_ids={}, provider_state={},
        attempt_started_at=now, lease_expires_at=now + LEASE, reconciliation=[], reconcile_attempts=0,
        audit_request_id=context.request_id if context else None)
    try:
        with db.begin_nested():
            db.add(op)
            db.flush()
    except IntegrityError:
        # A concurrent request won the race (same key, or another open operation on the target).
        existing = db.scalar(select(AdsOperation).where(AdsOperation.idempotency_key == key))
        if existing is not None:
            return Begun(_replayed(existing, fp), True)
        if (other := open_operation(db, target_key)) is not None:
            raise _blocked(other) from None
        raise OperationInProgress("Another change to this ad was just started. Wait for it to finish.") from None
    return Begun(op, False)


def _replayed(existing: AdsOperation, fp: str) -> AdsOperation:
    if existing.request_fingerprint != fp:
        raise IdempotencyKeyReused("This request reuses an idempotency key that belongs to a different change. Nothing was sent.",
                                   details={"operationId": existing.id})
    if existing.state in ("pending", "in_progress"):
        raise _blocked(existing)
    return existing


# ------------------------------------------------------------------------------------------------ transitions
def add_evidence(op: AdsOperation, source: str, result: str, detail: Any = None, *, now: datetime | None = None) -> None:
    entry = {"at": now_iso(now), "source": source, "result": result}
    if detail is not None:
        entry["detail"] = detail
    op.reconciliation = [*(op.reconciliation or []), entry]  # new list: JSONB change detected


def start(op: AdsOperation) -> None:
    if op.state != "pending":
        raise _blocked(op)
    op.state = "in_progress"


def confirm(op: AdsOperation, *, provider_ids: dict | None = None, provider_state: dict | None = None, source: str = "provider_response",
            now: datetime | None = None) -> None:
    op.state = "confirmed"
    _finish(op, provider_ids, provider_state, now)
    op.error_class = op.error_message = None
    add_evidence(op, source, "confirmed", now=now)


def reject(op: AdsOperation, error_class: str, message: str, *, provider_ids: dict | None = None, provider_state: dict | None = None,
           source: str = "provider_response", now: datetime | None = None) -> None:
    """Definitely not applied (``error_class`` ``not_sent`` / ``provider_rejected`` / ``partial`` / …)."""
    op.state = "rejected"
    _finish(op, provider_ids, provider_state, now)
    op.error_class, op.error_message = error_class[:40], (message or "")[:400]
    add_evidence(op, source, error_class, now=now)


def mark_unknown(op: AdsOperation, error_class: str, message: str, *, provider_ids: dict | None = None, now: datetime | None = None) -> None:
    now = now or utcnow()
    op.state = "unknown"
    _finish(op, provider_ids, None, now)
    op.error_class, op.error_message = error_class[:40], (message or "")[:400]
    op.next_reconcile_at = now + RECONCILE_MIN_AGE
    add_evidence(op, "provider_response", "unknown", {"error_class": op.error_class}, now=now)


def _finish(op: AdsOperation, provider_ids: dict | None, provider_state: dict | None, now: datetime | None) -> None:
    if provider_ids:
        op.provider_ids = {**(op.provider_ids or {}), **provider_ids}
    if provider_state:
        op.provider_state = {**(op.provider_state or {}), **provider_state}
    op.attempt_finished_at = now or utcnow()
    op.lease_expires_at = None


# The application's own attempt time first: PostgreSQL's now() is the same for every row of one transaction.
NEWEST_FIRST = (AdsOperation.attempt_started_at.desc().nulls_last(), AdsOperation.created_at.desc(), AdsOperation.id.desc())


def latest_for_draft(db: Session, draft_id: str) -> AdsOperation | None:
    return db.scalar(select(AdsOperation).where(AdsOperation.draft_id == draft_id).order_by(*NEWEST_FIRST).limit(1))


def list_operations(db: Session, *, draft_id: str | None = None, state: str | None = None, limit: int = 50) -> list[AdsOperation]:
    query = select(AdsOperation).order_by(*NEWEST_FIRST).limit(limit)
    if draft_id:
        query = query.where(AdsOperation.draft_id == draft_id)
    if state == "open":
        query = query.where(AdsOperation.state.in_(ADS_OPERATION_OPEN_STATES))
    elif state:
        query = query.where(AdsOperation.state == state)
    return list(db.scalars(query))


def get_operation(db: Session, op_id: str, *, lock: bool = False) -> AdsOperation:
    query = select(AdsOperation).where(AdsOperation.id == op_id)
    if lock:
        query = query.with_for_update()
    op = db.scalar(query)
    if op is None:
        raise NotFoundError("Advertising operation", op_id)
    return op


# ------------------------------------------------------------------------------------------------ draft bookkeeping
UNRESOLVED_MESSAGE = ("Meta did not confirm this change ({operation}): it may or may not have been applied. NADIA will not resend it. "
                      "Use 'Check with Meta', or ask an Owner or Admin to record what Meta Ads Manager shows.")


def mark_draft_unresolved(draft: AdsStudioDraft, op: AdsOperation, detail: str, *, now: datetime | None = None) -> None:
    """The Unit 4 representation, kept so the older release (and its downgrade guard) also sees the draft as unresolved."""
    draft.status = "unresolved"
    draft.error = UNRESOLVED_MESSAGE.format(operation=op.operation)
    draft.result = {**(draft.result or {}), "unresolved": {"operation": op.operation, "at": now_iso(now), "detail": (detail or "")[:200],
                                                           "operation_id": op.id}}


# ------------------------------------------------------------------------------------------------ lease reaper
def reap_expired(db: Session, *, now: datetime | None = None, limit: int = 100) -> int:
    """An operation still ``pending`` / ``in_progress`` after its lease belongs to a request or worker that died: it may
    have been sent, so it becomes ``unknown`` (never a retry). Rows locked by a live request are skipped."""
    from app.core.tenancy import active_workspace, bind_workspace, unbind_workspace

    now = now or utcnow()
    bound = active_workspace(db)
    rows = list(db.scalars(select(AdsOperation).where(AdsOperation.state.in_(("pending", "in_progress")),
                                                      AdsOperation.lease_expires_at < now)
                           .order_by(AdsOperation.lease_expires_at).limit(limit).with_for_update(skip_locked=True)))
    for op in rows:
        if bound is None:
            bind_workspace(db, op.workspace_id)  # notifications and the draft belong to the operation's workspace
        op.state = "unknown"
        op.error_class = "interrupted"
        op.error_message = "The request or worker sending this change stopped before recording Meta's answer. It may have been applied."
        op.lease_expires_at = None
        op.next_reconcile_at = now + RECONCILE_MIN_AGE
        add_evidence(op, "lease_reaper", "unknown", {"reason": "lease_expired"}, now=now)
        if any(e.get("source") == "disconnect" for e in op.reconciliation or []):
            _needs_person(op, "credential_disconnected", now)
            op.error_class = "credential_disconnected"
        if op.draft_id:
            draft = db.get(AdsStudioDraft, op.draft_id)
            if draft is not None:
                mark_draft_unresolved(draft, op, "interrupted", now=now)
        _notify_unresolved(db, op, now=now)
        db.flush()
        if bound is None:
            unbind_workspace(db)
    return len(rows)


def _notify_unresolved(db: Session, op: AdsOperation, *, now: datetime | None = None) -> None:
    from app.services import notification_events

    try:
        notification_events.ads_operation_unresolved(db, workspace_id=op.workspace_id, operation_id=op.id, operation=op.operation, now=now)
    except Exception:  # noqa: BLE001 — a notification problem never changes the journal
        logger.warning("ads operation notification failed op=%s", op.id)


def notify_unresolved(db: Session, op: AdsOperation, *, now: datetime | None = None) -> None:
    _notify_unresolved(db, op, now=now)


# ------------------------------------------------------------------------------------------------ reconciliation
@dataclass
class ReconcileOutcome:
    state: str
    decided: bool
    message: str


def _schedule_next(op: AdsOperation, now: datetime) -> None:
    attempt = max(0, (op.reconcile_attempts or 0) - 1)
    op.next_reconcile_at = now + RECONCILE_BACKOFF[min(attempt, len(RECONCILE_BACKOFF) - 1)]


def _needs_person(op: AdsOperation, reason: str, now: datetime) -> None:
    op.state = "reconciliation_required"
    op.next_reconcile_at = None
    add_evidence(op, "reconciler", "reconciliation_required", {"reason": reason}, now=now)


def _undecided(op: AdsOperation, reason: str, now: datetime, *, detail: Any = None) -> ReconcileOutcome:
    add_evidence(op, "reconciler", "insufficient_evidence", {"reason": reason, **({"detail": detail} if detail else {})}, now=now)
    if op.state == "unknown" and (op.reconcile_attempts or 0) >= RECONCILE_MAX_AUTO_ATTEMPTS:
        _needs_person(op, "automatic checks could not decide", now)
    elif op.state == "unknown":
        _schedule_next(op, now)
    return ReconcileOutcome(op.state, False, reason)


def reconcile(db: Session, settings, op_id: str, *, transport=None, trigger: str = "manual", now: datetime | None = None) -> ReconcileOutcome:
    """Read-only reconciliation of one ``unknown`` / ``reconciliation_required`` operation. Never writes to Meta."""
    from app.services.ads.studio.meta import MetaPublishError

    from . import controls

    now = now or utcnow()
    op = get_operation(db, op_id, lock=True)
    if op.state not in ADS_OPERATION_UNRESOLVED_STATES:
        raise OperationNotResolvable("This operation is not waiting for reconciliation.", details={"state": op.state})
    if op.attempt_started_at and now - op.attempt_started_at < RECONCILE_MIN_AGE:
        return ReconcileOutcome(op.state, False, "too_early")
    op.reconcile_attempts = (op.reconcile_attempts or 0) + 1
    op.last_reconciled_at = now
    add_evidence(op, f"reconciler:{trigger}", "started", now=now)
    draft = db.get(AdsStudioDraft, op.draft_id) if op.draft_id else None
    try:
        client = controls.read_client_for_operation(db, settings, op, draft, transport=transport)
    except controls.CredentialMismatch as exc:
        out = _undecided(op, "credential_changed", now, detail=str(exc))
        if op.state == "unknown":
            _needs_person(op, "the credential or ad account changed since the operation", now)
        return ReconcileOutcome(op.state, False, out.message)
    except Exception as exc:  # noqa: BLE001 — no credential to read with: a person must decide
        return _undecided(op, "no_read_credential", now, detail=exc.__class__.__name__)
    try:
        with client:
            if op.operation in STATUS_TARGET:
                return _reconcile_status(db, op, draft, client, now)
            if op.operation in ("budget", "rename", "edit"):
                return _reconcile_field(db, op, draft, client, now)
            if op.operation == "copy":
                # No documented read lists a campaign's copies: a person checks Ads Manager (never resent, never guessed).
                _needs_person(op, "Meta documents no read that lists a campaign's copies; check Ads Manager", now)
                return ReconcileOutcome(op.state, False, "copy_needs_person")
            return _reconcile_publish(db, op, draft, client, now)
    except MetaPublishError as exc:
        # A lookup that is unavailable proves nothing: never "failed" because of it.
        return _undecided(op, "lookup_unavailable", now, detail={"code": exc.code})


def _objects(op: AdsOperation) -> list[tuple[str, str]]:
    objs = op.request.get("objects") or {}
    order = ("campaign_id", "ad_set_id", "ad_id")
    return [(k, str(objs[k])) for k in order if objs.get(k)] + [(k, str(v)) for k, v in objs.items() if k not in order and v]


def _reconcile_status(db: Session, op: AdsOperation, draft: AdsStudioDraft | None, client, now: datetime) -> ReconcileOutcome:
    target = STATUS_TARGET[op.operation]
    objects = _objects(op) or [(k, str(v)) for k, v in (op.provider_ids or {}).items() if k in ("campaign_id", "ad_set_id", "ad_id") and v]
    if not objects:
        return _undecided(op, "no_known_objects", now)
    state: dict[str, dict] = {}
    for key, node in objects:
        row = client.read_object(node, "id,status,effective_status")
        state[key.removesuffix("_id")] = {"id": node, "status": row.get("status"), "effective_status": row.get("effective_status"),
                                          "read_at": now_iso(now)}
    op.provider_state = {**(op.provider_state or {}), **state}
    statuses = [v.get("status") for v in state.values()]
    add_evidence(op, "provider_read", "status", {k: v.get("status") for k, v in state.items()}, now=now)
    previous = op.request.get("previous_status")
    settled = op.attempt_started_at is None or now - op.attempt_started_at >= RECONCILE_SETTLE
    if all(s == target for s in statuses):
        op.state = "confirmed"
        op.next_reconcile_at = None
        add_evidence(op, "provider_read", "confirmed", now=now)
        _apply_confirmed_status(db, draft, op)
        return ReconcileOutcome("confirmed", True, "Meta reports the requested status.")
    if settled and previous and all(s == previous for s in statuses):
        # Meta documents no deadline after which an accepted write can no longer take effect, so "still the previous
        # status" is evidence, not proof. Closing the operation would unblock a second write that a late execution of
        # this one could then collide with. A person checks Ads Manager and records the outcome.
        op.provider_state = {**(op.provider_state or {}), "observed": "previous_value"}
        _needs_person(op, "Meta still reports the previous status; Meta gives no guarantee that the change cannot still apply", now)
        return ReconcileOutcome(op.state, False, "previous_value_observed")
    if settled and any(s == target for s in statuses):
        # Some objects changed, some did not (yet). Kept per object in provider_state, never reported as done or failed.
        op.provider_state = {**(op.provider_state or {}), "observed": "partial"}
        _needs_person(op, "Meta reports the requested status on some objects only", now)
        return ReconcileOutcome(op.state, False, "partial_observed")
    return _undecided(op, "status_not_settled", now, detail={k: v.get("status") for k, v in state.items()})


def _apply_confirmed_status(db: Session, draft: AdsStudioDraft | None, op: AdsOperation) -> None:
    if draft is None:
        return
    from . import controls

    draft.status = "active" if STATUS_TARGET[op.operation] == "ACTIVE" else "built"
    draft.error = None
    draft.result = {**(draft.result or {}), "provider_state": controls.provider_state_record(op.provider_state, source="reconciliation")}
    controls.sync_campaign_status(db, draft)


def _reconcile_field(db: Session, op: AdsOperation, draft: AdsStudioDraft | None, client, now: datetime) -> ReconcileOutcome:
    node = op.request.get("object_id")
    if not node:
        return _undecided(op, "no_known_objects", now)
    if op.operation == "budget":
        row = client.read_object(node, "id,daily_budget")
        try:
            current = int(row.get("daily_budget")) / 100
        except (TypeError, ValueError):
            return _undecided(op, "budget_not_readable", now)
        wanted, previous = float(op.request["daily_budget"]), float(op.request.get("previous_daily_budget") or 0)
        seen: Any = current
        applied = abs(current - wanted) < 0.005
        not_applied = abs(current - previous) < 0.005
    elif op.operation == "edit":
        from . import edits

        seen, applied, not_applied = edits.observe(client, op)
    else:
        row = client.read_object(node, "id,name")
        seen = row.get("name")
        applied = seen == op.request.get("name")
        not_applied = seen == op.request.get("previous_name")
    add_evidence(op, "provider_read", op.operation, {"value": seen}, now=now)
    settled = op.attempt_started_at is None or now - op.attempt_started_at >= RECONCILE_SETTLE
    if applied:
        op.state, op.next_reconcile_at = "confirmed", None
        add_evidence(op, "provider_read", "confirmed", now=now)
        if draft is not None:
            from . import controls

            controls.apply_field_change(draft, op)
            draft.status = op.request.get("previous_draft_status") or draft.status
            draft.error = None
        return ReconcileOutcome("confirmed", True, "Meta reports the requested value.")
    if settled and not_applied:
        # Evidence, not proof (no documented provider deadline): a person decides; the target stays blocked meanwhile.
        _needs_person(op, "Meta still reports the previous value; Meta gives no guarantee that the change cannot still apply", now)
        return ReconcileOutcome(op.state, False, "previous_value_observed")
    if settled:
        _needs_person(op, "Meta reports a third value (someone else may have changed it)", now)
        return ReconcileOutcome(op.state, False, "third_value")
    return _undecided(op, "value_not_settled", now)


def _reconcile_publish(db: Session, op: AdsOperation, draft: AdsStudioDraft | None, client, now: datetime) -> ReconcileOutcome:
    """Find the object of the step whose answer never arrived, by the reference in its name, under its parent."""
    ids = dict(op.provider_ids or {})
    step = op.request.get("pending_step") or next((s for s in PUBLISH_STEPS if s not in ids and s not in ("lead_form_id", "image_hash")), None)
    ref = op.provider_ref
    if op.request.get("target_ad_set_id") and step in ("campaign_id", "ad_set_id"):
        step = None  # ads added to an existing ad set create no campaign or ad set: never search for one
    if not ref or step in (None, "lead_form_id", "image_hash"):
        # No name reference (Unit 4 publishes), or a step Meta cannot be searched for by name: a person decides.
        _needs_person(op, f"no deterministic lookup for step {step or 'unknown'}", now)
        return ReconcileOutcome(op.state, False, "no_lookup")
    fields = "id,name,status,effective_status"
    if step == "campaign_id":
        rows = client.list_edge(f"/{client.account}/campaigns", fields, filtering=[{"field": "name", "operator": "CONTAIN", "value": ref}])
    elif step == "ad_set_id" and ids.get("campaign_id"):
        rows = client.list_edge(f"/{ids['campaign_id']}/adsets", fields)
    elif step == "creative_id":
        rows = client.list_edge(f"/{client.account}/adcreatives", "id,name", filtering=[{"field": "name", "operator": "CONTAIN", "value": ref}])
    elif step == "ad_id" and (ids.get("ad_set_id") or op.request.get("target_ad_set_id")):
        # A new campaign's ad set, or the existing ad set new ads were added to (several ads, one budget).
        rows = client.list_edge(f"/{ids.get('ad_set_id') or op.request['target_ad_set_id']}/ads", fields)
    else:
        _needs_person(op, f"parent of step {step} unknown", now)
        return ReconcileOutcome(op.state, False, "no_parent")
    matches = [r for r in rows if ref in str(r.get("name") or "") and r.get("id")]  # client-side check: filters are unverified
    add_evidence(op, "provider_lookup", "matches", {"step": step, "count": len(matches), "ids": [str(r["id"]) for r in matches][:10]}, now=now)
    if len(matches) > 1:
        _needs_person(op, "duplicate_detected", now)
        op.provider_state = {**(op.provider_state or {}), "duplicates": {"step": step, "ids": [str(r["id"]) for r in matches]}}
        return ReconcileOutcome(op.state, False, "duplicate_detected")
    if not matches:
        # Not proof that nothing was created (eventual consistency, filters, archived objects).
        return _undecided(op, "no_match_found", now, detail={"step": step})
    found = str(matches[0]["id"])
    ids[step] = found
    op.provider_ids = ids
    op.next_reconcile_at = None
    if draft is not None:
        draft.meta_ids = {**(draft.meta_ids or {}), step: found}
    if step == "ad_id" and int(op.request.get("ads") or 1) <= 1:
        op.state = "confirmed"
        add_evidence(op, "provider_lookup", "confirmed", {"step": step, "id": found}, now=now)
        if draft is not None:
            draft.status, draft.error = "built", None
        return ReconcileOutcome("confirmed", True, "Meta has the ad (paused): the publish completed.")
    # The step exists; NADIA stopped after it, so the later steps were never sent. Definite partial outcome.
    op.state = "rejected"
    op.error_class = "partial"
    add_evidence(op, "provider_lookup", "partial", {"step": step, "id": found}, now=now)
    if draft is not None:
        left = ", ".join(k.replace("_id", "").replace("_", " ") for k in ids if k != "image_hash")
        draft.status = "failed"
        draft.error = (f"Publishing stopped after an unconfirmed step. Meta has these objects, all paused (no spend): {left}. "
                       "Nothing after them was sent. Duplicate the draft to try again.")
    return ReconcileOutcome("rejected", True, "Publishing stopped part-way; the objects Meta has are paused.")


def reconcile_due(session_factory, settings, *, transport=None, now: datetime | None = None, limit: int = 25) -> dict[str, int]:
    """Beat task body: reap expired leases, then reconcile due ``unknown`` operations (live workspaces only)."""
    from app.core.tenancy import bind_workspace
    from app.services.demo_policy import live_workspace

    now = now or utcnow()
    counts = {"reaped": 0, "checked": 0, "decided": 0}
    with session_factory() as db:
        counts["reaped"] = reap_expired(db, now=now)
        db.commit()
        due = list(db.execute(select(AdsOperation.id, AdsOperation.workspace_id).where(
            AdsOperation.state == "unknown", AdsOperation.next_reconcile_at <= now, live_workspace(AdsOperation.workspace_id))
            .order_by(AdsOperation.next_reconcile_at).limit(limit)))
    for op_id, workspace_id in due:
        with session_factory() as db:
            bind_workspace(db, workspace_id)
            try:
                outcome = reconcile(db, settings, op_id, transport=transport, trigger="scheduled", now=now)
                counts["checked"] += 1
                counts["decided"] += int(outcome.decided)
                db.commit()
            except Exception as exc:  # noqa: BLE001 — one operation never stops the others
                db.rollback()
                logger.warning("ads reconcile failed op=%s error=%s", op_id, exc.__class__.__name__)
    return counts


# ------------------------------------------------------------------------------------------------ manual resolution
MANUAL_OUTCOMES = {
    "publish": ("created_paused", "nothing_created"),
    "activate": ("applied", "not_applied"),
    "resume": ("applied", "not_applied"),
    "pause": ("applied", "not_applied"),
    "budget": ("applied", "not_applied"),
    "rename": ("applied", "not_applied"),
    "edit": ("applied", "not_applied"),
    # A person who finds a copy in Ads Manager records it; NADIA does not track an id it never received.
    "copy": ("applied", "not_applied"),
}


def resolve_manually(db: Session, op_id: str, *, member_id: str, member_name: str, outcome: str, statement: str,
                     provider_ids: dict[str, str] | None, now: datetime | None = None, settings=None, transport=None,
                     external: bool = False) -> AdsOperation:
    """An Owner/Admin records what they verified in Meta Ads Manager. Human evidence, never shown as Meta's.

    B1: Meta ids a person enters are verified with Meta (read-only) before they are accepted: each object is in the
    operation's ad account, the ad / ad set / campaign hierarchy holds, and each new object carries this operation's
    ``[ref]`` name tag, unless the person marks the objects *external* (then every later change to them follows the
    workspace's external-campaign setting, B3). Any mismatch refuses the resolution; the evidence is stored."""
    from app.services.audit import record_user_change

    from . import controls

    now = now or utcnow()
    op = get_operation(db, op_id, lock=True)
    if op.state not in ADS_OPERATION_UNRESOLVED_STATES:
        raise OperationNotResolvable("Only an operation whose Meta outcome is unknown can be resolved by a person.",
                                     details={"state": op.state})
    allowed = MANUAL_OUTCOMES[op.operation]
    if outcome not in allowed:
        raise UnprocessableError(f"Choose one of: {', '.join(allowed)}.", details={"field": "outcome", "allowed": list(allowed)})
    text = " ".join((statement or "").split())
    if len(text) < 10:
        raise UnprocessableError("Describe what you checked in Meta Ads Manager (at least 10 characters).", details={"field": "statement"})
    ids = {k: str(v) for k, v in (provider_ids or {}).items() if k in ("campaign_id", "ad_set_id", "creative_id", "ad_id") and v}
    for key, value in ids.items():
        if not value.isdigit() or len(value) > 32:
            raise UnprocessableError(f"{key} must be the numeric Meta id shown in Ads Manager.", details={"field": key})
    # Ads added to an existing ad set create no campaign or ad set: only the ad id is needed.
    required = ("ad_id",) if op.request.get("target_ad_set_id") else ("campaign_id", "ad_set_id", "ad_id")
    if op.operation == "publish" and outcome == "created_paused" and not all(ids.get(k) or (op.provider_ids or {}).get(k) for k in required):
        raise UnprocessableError("Enter the ad id you found in Ads Manager." if len(required) == 1 else
                                 "Enter the campaign, ad set and ad ids you found in Ads Manager.", details={"field": "providerIds"})
    verification = None
    if ids:
        verification = verify_provider_ids(db, settings, op, ids, external=external, transport=transport)
    draft = db.get(AdsStudioDraft, op.draft_id, with_for_update=True) if op.draft_id else None
    op.state = "manually_resolved"
    op.resolved_by_member_id = member_id
    op.resolved_at = now
    op.next_reconcile_at = None
    op.resolution = {"kind": "human", "outcome": outcome, "statement": text[:1000], "by": member_name, "member_id": member_id,
                     "at": now_iso(now), "provider_ids": ids, "basis": "Meta Ads Manager, checked by a person"}
    if ids:
        op.provider_ids = {**(op.provider_ids or {}), **ids}
        op.resolution = {**op.resolution, "verified": verification, "external": bool(external)}
        add_evidence(op, "meta_read", "ids_verified", verification, now=now)
    add_evidence(op, "person", outcome, {"member_id": member_id}, now=now)
    if draft is not None:
        controls.apply_manual_resolution(db, draft, op, outcome)
        if ids and external:
            draft.result = {**(draft.result or {}), "external_objects": True}  # B3 governs every later change
    record_user_change(
        db, category="campaigns", kind="Ad Updated", icon="campaign", title="Advertising operation resolved by a person",
        summary=f"{member_name} recorded the outcome of {op.operation} ({op.id}) as '{outcome}' after checking Meta Ads Manager.",
        target_label=op.draft_id or op.target_key, target_to="/ads/studio", module="Ads",
        payload={"operationId": op.id, "operation": op.operation, "outcome": outcome, "draftId": op.draft_id, "providerIds": ids,
                 "evidence": "human"},
        narrative_suffix="Recorded by a person; not a confirmation from Meta.")
    db.flush()
    return op


ID_FIELDS = {"campaign_id": "id,name,account_id", "ad_set_id": "id,name,account_id,campaign_id",
             "creative_id": "id,name,account_id", "ad_id": "id,name,account_id,campaign_id,adset_id,creative{id}"}


class ProviderIdsRejected(UnprocessableError):
    code = "provider_ids_rejected"


def verify_provider_ids(db: Session, settings, op: AdsOperation, ids: dict[str, str], *, external: bool, transport=None) -> dict:
    """B1: read each object (GET only, read-only client) and check account, hierarchy and provenance. Returns evidence."""
    from . import controls
    from .studio.meta import MetaPublishError

    def refuse(message: str, **details) -> None:
        raise ProviderIdsRejected(message + " Nothing was recorded.", details={"field": "providerIds", **details})

    if settings is None:
        refuse("NADIA cannot verify these ids with Meta here.", reason="unverifiable")
    draft = db.get(AdsStudioDraft, op.draft_id) if op.draft_id else None
    merged = {**{k: str(v) for k, v in (op.provider_ids or {}).items() if k in ID_FIELDS and v}, **ids}
    objects: dict[str, dict] = {}
    try:
        with controls.read_client_for_operation(db, settings, op, draft, transport=transport) as client:
            account = (op.ad_account_id or client.cfg.account_id or "").removeprefix("act_")
            for key, value in merged.items():
                objects[key] = client.read_object(value, ID_FIELDS[key])
    except MetaPublishError as exc:
        refuse(f"NADIA could not read these ids from Meta ({exc.safe_message}).", reason="unreadable")
    except ApiError as exc:
        refuse(f"NADIA could not verify these ids with Meta: {exc.message}", reason="unverifiable")
    for key, obj in objects.items():
        if str(obj.get("id") or "") != merged[key]:
            refuse(f"Meta did not return the object {merged[key]} ({key}).", reason="not_found", key=key)
        if not account or str(obj.get("account_id") or "").removeprefix("act_") != account:
            refuse(f"The object {merged[key]} ({key}) is not in this operation's ad account.", reason="account_mismatch", key=key)
    ad, ad_set = objects.get("ad_id"), objects.get("ad_set_id")
    if ad is not None and merged.get("ad_set_id") and str(ad.get("adset_id") or "") != merged["ad_set_id"]:
        refuse("The ad does not belong to the given ad set.", reason="hierarchy", key="ad_id")
    if ad is not None and merged.get("campaign_id") and str(ad.get("campaign_id") or "") != merged["campaign_id"]:
        refuse("The ad does not belong to the given campaign.", reason="hierarchy", key="ad_id")
    if ad is not None and merged.get("creative_id") and str((ad.get("creative") or {}).get("id") or "") != merged["creative_id"]:
        refuse("The ad does not use the given creative.", reason="hierarchy", key="ad_id")
    if ad_set is not None and merged.get("campaign_id") and str(ad_set.get("campaign_id") or "") != merged["campaign_id"]:
        refuse("The ad set does not belong to the given campaign.", reason="hierarchy", key="ad_set_id")
    tag = f"[{op.provider_ref}]" if op.provider_ref else None
    untagged = [k for k in ids if not (tag and tag in str(objects[k].get("name") or ""))]
    if untagged and not external:
        refuse("These objects do not carry this operation's reference in their names, so NADIA cannot tell they are the ones it "
               "created. If they were created in Ads Manager, mark them as external.", reason="provenance", keys=untagged)
    return {"account_id": account, "objects": {k: {"id": merged[k], "name": str(objects[k].get("name") or "")[:200]} for k in objects},
            "provenance": "external" if untagged else "tagged", "ref": op.provider_ref}


# ------------------------------------------------------------------------------------------------ output
def operation_out(op: AdsOperation, names: dict[str, str] | None = None) -> dict[str, Any]:
    names = names or {}
    resolution = op.resolution or None
    return {
        "id": op.id, "draftId": op.draft_id, "targetKey": op.target_key, "operation": op.operation, "state": op.state,
        "initiatedBy": op.initiated_by, "initiatedByName": names.get(op.initiated_by_member_id or ""),
        "credentialKind": op.credential_kind, "adAccountId": op.ad_account_id, "request": _safe_request(op.request or {}),
        "providerIds": op.provider_ids or {}, "providerState": op.provider_state or {}, "errorClass": op.error_class,
        "errorMessage": op.error_message, "evidence": list(op.reconciliation or [])[-20:], "reconcileAttempts": op.reconcile_attempts or 0,
        "lastReconciledAt": op.last_reconciled_at.isoformat(timespec="seconds") if op.last_reconciled_at else None,
        "nextReconcileAt": op.next_reconcile_at.isoformat(timespec="seconds") if op.next_reconcile_at else None,
        "attemptStartedAt": op.attempt_started_at.isoformat(timespec="seconds") if op.attempt_started_at else None,
        "attemptFinishedAt": op.attempt_finished_at.isoformat(timespec="seconds") if op.attempt_finished_at else None,
        "resolution": {k: v for k, v in resolution.items() if k != "member_id"} if resolution else None,
        "resolvedAt": op.resolved_at.isoformat(timespec="seconds") if op.resolved_at else None,
        "evidenceKind": "human" if op.state == "manually_resolved" else ("provider" if op.state in ("confirmed", "rejected") else None),
        "createdAt": op.created_at.isoformat(timespec="seconds") if op.created_at else None,
        "allowedOutcomes": list(MANUAL_OUTCOMES.get(op.operation, ())) if op.state in ADS_OPERATION_UNRESOLVED_STATES else [],
    }


SAFE_REQUEST_KEYS = ("status", "previous_status", "daily_budget", "previous_daily_budget", "name", "previous_name", "objects",
                     "object_id", "pending_step", "source", "platform", "via", "target")


def _safe_request(request: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in request.items() if k in SAFE_REQUEST_KEYS}
