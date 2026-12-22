"""Signed data-deletion lifecycle shared by the Facebook and Instagram callbacks (P0-5). See docs/PRIVACY.md §5.

Lifecycle of one receipt (``instagram_data_deletion_requests``; the table name predates the Facebook callback):

* the callback verifies the provider's own signature (unchanged), takes the grant lock, and looks for a receipt with the
  same request digest: a replayed request returns that receipt and deletes nothing new;
* no stored identity matches → ``pending`` (identity unresolved). Nothing is guessed. ``reapply`` later applies it only to
  connections that already existed when the request arrived (a grant given *after* a deletion request is a new grant);
* matched → mandatory classes are removed in every workspace where the identity matches; configurable classes follow
  each workspace's own policy and legal holds; the receipt is ``completed`` when nothing linked was retained, else
  ``partially_retained`` (retained classes carry reason codes);
* ``failed`` marks a pending receipt whose later re-application raised (needs investigation).

A receipt holds the user-ID hash, counts and reason codes only. Per-workspace detail lives in ``workspace_outcomes``
(never returned publicly) so each workspace's administrators see only their own part.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import InstagramDataDeletionRequest
from app.services.common import utcnow

from . import classes, policies

logger = logging.getLogger("nadia.privacy")

RECEIPT_STATES = ("pending", "completed", "partially_retained", "failed")
# Reason codes a receipt may carry (public): never workspace names, hold reasons or identifiers.
REASONS = ("policy", "legal_hold", "not_linked_to_identity", "protected", "dependency")
NOT_LINKED = ("lead_pii", "messages")  # submitted by prospects / customers, not by the person who connected Meta


def state_of(receipt: InstagramDataDeletionRequest) -> str:
    """Receipts written before Unit 8 have no state: completed_at set → completed, else pending."""
    return receipt.state or ("completed" if receipt.completed_at else "pending")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def request_digest(signed_request: str) -> str:
    return digest(signed_request.split(".", 1)[1])


def replayed(db: Session, request_hash: str) -> InstagramDataDeletionRequest | None:
    return db.scalar(select(InstagramDataDeletionRequest).where(InstagramDataDeletionRequest.request_digest == request_hash))


def previous(db: Session, provider: str, user_hash: str) -> InstagramDataDeletionRequest | None:
    """The latest receipt for the same person (a retried request after its records were removed, or still unmatched)."""
    return db.scalar(select(InstagramDataDeletionRequest).where(
        InstagramDataDeletionRequest.provider == provider, InstagramDataDeletionRequest.provider_user_hash == user_hash,
    ).order_by(InstagramDataDeletionRequest.requested_at.desc()).limit(1))


def new_receipt(db: Session, provider: str, user_hash: str, request_hash: str | None) -> InstagramDataDeletionRequest:
    now = utcnow()
    receipt = InstagramDataDeletionRequest(confirmation_code=secrets.token_hex(12), provider_user_hash=user_hash,
                                           requested_at=now, completed_at=None, connections_affected=0, provider=provider,
                                           state="pending", request_digest=request_hash, updated_at=now,
                                           outcome=_empty(), workspace_outcomes={})
    db.add(receipt)
    return receipt


def _entry() -> dict:
    return {"deleted": 0, "anonymised": 0, "retained": 0, "reasons": []}


def _empty() -> dict:
    out = {name: _entry() for name in classes.MANDATORY_DELETION_CLASSES + classes.CONFIGURABLE_NAMES}
    for name in NOT_LINKED:
        out[name]["reasons"] = ["not_linked_to_identity"]
    return out


class Outcome:
    """Builds one receipt's per-class, per-workspace outcome."""

    def __init__(self) -> None:
        self.workspaces: dict[str, dict] = {}

    def add(self, workspace_id: str, data_class: str, *, deleted: int = 0, retained: int = 0, reason: str | None = None) -> None:
        ws = self.workspaces.setdefault(workspace_id, _empty())
        entry = ws[data_class]
        entry["deleted"] += deleted
        entry["retained"] += retained
        if retained and reason and reason not in entry["reasons"]:
            entry["reasons"].append(reason)

    def total(self) -> dict:
        out = _empty()
        for ws in self.workspaces.values():
            for name, entry in ws.items():
                for key in ("deleted", "anonymised", "retained"):
                    out[name][key] += entry[key]
                out[name]["reasons"] = sorted(set(out[name]["reasons"]) | set(entry["reasons"]))
        return out


def configurable_decision(db: Session, workspace_id: str, data_class: str, *, mandatory_for_provider: bool) -> tuple[bool, str | None]:
    """(delete?, reason if retained) for the configurable rows linked to a matched identity in one workspace.

    A legal hold always keeps them. Otherwise Instagram grant content is removed (``mandatory_for_provider``, the existing
    behaviour and R1.2-7 §7), and Facebook content follows the workspace policy (absent ⇒ retain)."""
    if policies.active_holds(db, data_class, workspace_id=workspace_id):
        return False, "legal_hold"
    if mandatory_for_provider:
        return True, None
    eff = policies.effective(db, data_class, workspace_id=workspace_id)
    return (True, None) if eff.action == "delete" else (False, "policy")


def finish(receipt: InstagramDataDeletionRequest, outcome: Outcome, connections: int) -> InstagramDataDeletionRequest:
    total = outcome.total()
    now = utcnow()
    receipt.outcome = total
    receipt.workspace_outcomes = outcome.workspaces
    receipt.connections_affected = connections
    retained = any(total[name]["retained"] for name in classes.CONFIGURABLE_NAMES)
    receipt.state = "partially_retained" if retained else "completed"
    receipt.completed_at = now
    receipt.updated_at = now
    return receipt


# Interim, factual wording kept from before Unit 8 (completed / pending); the approved public wording is REL-1 / D-1.
TEXT = {
    "facebook": {
        "completed": "NADIA deleted the Facebook credentials connected through your account and the identifier linking them to you.",
        "pending": "NADIA could not match this request to a stored Facebook connection. See the data deletion instructions.",
    },
    "instagram": {
        "completed": "Instagram integration data associated with this request was deleted.",
        "pending": "NADIA could not match this request to an Instagram connection. See the data deletion instructions.",
    },
}
PARTIAL = ("The credentials and identifiers for this request were deleted. Some linked records are kept, for the reasons "
           "listed with each data class.")


def public_view(receipt: InstagramDataDeletionRequest, provider: str) -> dict:
    """What the public status page shows: state, dates and per-class counts with reason codes. No identifiers, no
    workspace, no hold reasons. Backups and Meta's own copies are explicitly out of scope of the statement."""
    state = state_of(receipt)
    status = {"completed": "completed", "pending": "pending", "partially_retained": "partially_completed", "failed": "pending"}[state]
    text = TEXT[provider]
    detail = PARTIAL if state == "partially_retained" else text["completed" if state == "completed" else "pending"]
    classes_out = None
    if receipt.outcome and state in ("completed", "partially_retained"):
        classes_out = [{"dataClass": name, "label": classes.BY_NAME[name].label, "deleted": entry.get("deleted", 0),
                        "anonymised": entry.get("anonymised", 0), "retained": entry.get("retained", 0),
                        "reasons": [r for r in entry.get("reasons", []) if r in REASONS]}
                       for name, entry in receipt.outcome.items() if name in classes.BY_NAME]
    return {
        "confirmationCode": receipt.confirmation_code, "status": status, "state": state,
        "completedAt": receipt.completed_at.isoformat() if receipt.completed_at and state not in ("pending", "failed") else None,
        "detail": detail, "classes": classes_out,
        "scope": "Copies in database backups and data held by Meta are not covered by this receipt.",
    }


def workspace_view(receipt: InstagramDataDeletionRequest, workspace_id: str) -> dict:
    """A workspace administrator's view: only this workspace's part, no code (the code belongs to the requester)."""
    part = (receipt.workspace_outcomes or {}).get(workspace_id) or {}
    return {"provider": receipt.provider, "state": state_of(receipt), "requestedAt": receipt.requested_at.isoformat(),
            "completedAt": receipt.completed_at.isoformat() if receipt.completed_at else None,
            "classes": [{"dataClass": name, "label": classes.BY_NAME[name].label, **{k: part[name].get(k, 0) for k in ("deleted", "anonymised", "retained")},
                         "reasons": part[name].get("reasons", [])} for name in part if name in classes.BY_NAME]}


def connected_not_after(limit: datetime | None):
    """Filter helper: rows whose connection time is unknown or not after ``limit`` (None = no limit)."""
    from sqlalchemy import or_, true

    def condition(column):
        return true() if limit is None else or_(column.is_(None), column <= limit)

    return condition
