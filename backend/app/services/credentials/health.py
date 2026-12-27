"""Scheduled revalidation of stored Meta credentials (P1-20).

Which credentials, and how each is checked
------------------------------------------
=====================  ==============================  ===========================================================
kind                   credential                      check (host, auth)
=====================  ==============================  ===========================================================
facebook_business      Business Integration System     ``GET graph.facebook.com/{v}/debug_token`` with the Facebook
                       User token (also the workspace  app token (``FACEBOOK_APP_ID|secret``): is_valid, app_id,
                       Meta Ads credential)            scopes, granular_scopes, expires_at, data_access_expires_at
facebook_page          Page token (Login for Business  same ``debug_token`` call (Page tokens usually report
                       or Business Integration)        ``expires_at = 0``: no expiry)
instagram (unified)    Business Integration token      ``debug_token`` with the Instagram app token
                       per Instagram connection        (``INSTAGRAM_APP_ID|secret``), as at connect time
instagram (login)      Instagram Login long-lived      no token debugger on graph.instagram.com: a liveness probe
                       token                           ``GET graph.instagram.com/me?fields=user_id,username``; the
                                                       expiry is the one Instagram returned when the token was
                                                       issued or refreshed (``expires_in``)
=====================  ==============================  ===========================================================

Not checked here: the server-level legacy Marketing API token (``META_ADS_ACCESS_TOKEN``): it is configuration
managed by the operator, not a customer credential; a rejected call still surfaces as an Ads sync failure.

These are documented Graph API contracts; the tests drive them with mocked Meta responses only. No live call has
been made by this code yet (live verification is an open tracker item).

Statuses (``credential_health.status``)
---------------------------------------
* ``valid`` — Meta confirmed the token (and the permissions NADIA needs).
* ``expiring`` — valid, and Meta reported an expiry within the workspace's ``thresholds.tokenExpiryDays``.
* ``invalid`` — Meta said the token is not valid (expired, revoked, app removed) or its reported expiry passed:
  reconnect required.
* ``insufficient_permissions`` — valid, but a permission NADIA needs is no longer granted: reconnect required.
* ``unavailable`` — the check got no usable answer (timeout, rate limit, 5xx, malformed answer, or the inspection
  call itself was refused, e.g. an app-token problem). **Never** invalidates the credential; retried with backoff.
* ``unknown`` — not checked yet.

No expiry is invented: ``expires_at`` is only what Meta reported (``0`` / absent = no expiry). Nothing is renewed
here (Instagram Login refresh stays where it is; nothing else has a supported silent renewal).

Concurrency (X-5)
-----------------
One tick at a time (session advisory lock); each credential is claimed (``claimed_until``) before it is checked, so
two workers never check the same one. The check binds the credential's workspace before reading it, captures the
credential generation, calls Meta with no lock held, then re-locks the connection and applies the result only if the
generation is unchanged: a check of a replaced or revoked credential never touches the newer one.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.tenancy import bind_workspace
from app.models import CredentialHealth, FacebookBusinessConnection, FacebookPage, InstagramConnection, InstagramToken
from app.models.enums import IgConnectionStatus
from app.services import notification_events
from app.services.common import utcnow
from app.services.demo_policy import is_demo_workspace, live_workspace
from app.services.instagram.crypto import TokenCipher, TokenDecryptError

logger = logging.getLogger("nadia.credentials")

TICK_LOCK = 0x16_C4ED  # pg_try_advisory_lock key: one revalidation tick at a time
CLAIM_SECONDS = 300
RETRY_BASE_SECONDS = 300
DEFAULT_EXPIRY_DAYS = 7
IG_CHECKED = (IgConnectionStatus.connected, IgConnectionStatus.error)
PAGE_CHECKED = ("connected", "action_required")
RECONNECT = ("invalid", "insufficient_permissions")


@dataclass
class Target:
    kind: str
    connection_id: str
    workspace_id: str
    due: datetime | None = None


@dataclass
class Assessment:
    status: str  # valid | invalid | insufficient_permissions | unavailable (expiring is derived when applied)
    method: str
    expires_at: datetime | None = None
    data_access_expires_at: datetime | None = None
    missing: list[str] = field(default_factory=list)
    error_code: str | None = None
    retry_after: int | None = None
    info: dict[str, Any] = field(default_factory=dict)  # raw debug_token data for the business row (never stored/logged)


@dataclass
class Factories:
    facebook: Callable[[], Any]
    instagram: Callable[[], Any]
    cipher: Callable[[], TokenCipher]


def default_factories(settings: Settings) -> Factories:
    from app.services.facebook.provider import FacebookClient
    from app.services.instagram.provider import InstagramClient

    return Factories(facebook=lambda: FacebookClient(settings), instagram=lambda: InstagramClient(settings),
                     cipher=lambda: TokenCipher.from_settings(settings))


def _ts(value: object) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if isinstance(value, int) and 0 < value < 253402300799 else None


def expiry_days(db: Session) -> int:
    """The workspace's ``thresholds.tokenExpiryDays`` (bound session), else 7."""
    from app.services.notifications import workspace_preferences

    value = (workspace_preferences(db).get("thresholds") or {}).get("tokenExpiryDays")
    return value if isinstance(value, int) and 1 <= value <= 60 else DEFAULT_EXPIRY_DAYS


# ------------------------------------------------------------------------------------- tick
def run_due_checks(session_factory, settings: Settings, *, factories: Factories | None = None, now: datetime | None = None) -> dict:
    """Check a bounded batch of credentials whose check is due. Returns counts per outcome (no identifiers)."""
    if not settings.credential_check_enabled:
        return {"skipped": "disabled"}
    factories = factories or default_factories(settings)
    counts: dict[str, int] = {}
    with session_factory() as lock_session:
        if not lock_session.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": TICK_LOCK}).scalar():
            return {"skipped": "overlap"}
        try:
            with session_factory() as db:
                targets = due_targets(db, settings, now=now or utcnow())
            for target in targets:
                outcome = check_target(session_factory, settings, factories, target, now=now)
                counts[outcome] = counts.get(outcome, 0) + 1
        finally:
            lock_session.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": TICK_LOCK})
            lock_session.commit()
    logger.info("credential checks finished %s", counts)
    return counts


def due_targets(db: Session, settings: Settings, *, now: datetime) -> list[Target]:
    """Stored credentials of live workspaces (never a demonstration workspace) whose check is due, never checked first; at most the batch size (unbound read)."""
    limit = settings.credential_check_batch_size
    found: list[Target] = []

    def query(model, kind: str, *where):
        health = and_(CredentialHealth.kind == kind, CredentialHealth.connection_id == (model.workspace_id if kind == "facebook_business" else model.id))
        ident = model.workspace_id if kind == "facebook_business" else model.id
        rows = db.execute(
            select(ident, model.workspace_id, CredentialHealth.next_check_at)
            .outerjoin(CredentialHealth, health)
            .where(*where, live_workspace(model.workspace_id), or_(CredentialHealth.id.is_(None), CredentialHealth.next_check_at.is_(None), CredentialHealth.next_check_at <= now,
                               # a replaced credential (reconnect) is checked at once: the stored answer described the old one
                               and_(CredentialHealth.credential_generation.is_not(None),
                                    CredentialHealth.credential_generation != model.credential_generation)),
                   or_(CredentialHealth.claimed_until.is_(None), CredentialHealth.claimed_until < now))
            .order_by(CredentialHealth.next_check_at.asc().nulls_first()).limit(limit)
        ).all()
        found.extend(Target(kind, str(i), str(ws), due) for i, ws, due in rows)

    if settings.facebook_configured:
        query(FacebookBusinessConnection, "facebook_business", FacebookBusinessConnection.status == "connected",
              FacebookBusinessConnection.token_ciphertext.is_not(None))
        query(FacebookPage, "facebook_page", FacebookPage.status.in_(PAGE_CHECKED), FacebookPage.token_ciphertext.is_not(None))
    if settings.instagram_enabled:
        query(InstagramConnection, "instagram", InstagramConnection.status.in_(IG_CHECKED))
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    found.sort(key=lambda t: t.due or epoch)
    return found[:limit]


def claim(db: Session, target: Target, now: datetime) -> bool:
    """Take the credential for this worker (no two workers check the same one)."""
    until = now + timedelta(seconds=CLAIM_SECONDS)
    stmt = insert(CredentialHealth).values(
        id=f"crh_{secrets.token_hex(8)}", workspace_id=target.workspace_id, kind=target.kind, connection_id=target.connection_id,
        status="unknown", claimed_until=until,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["kind", "connection_id"], set_={"claimed_until": until},
        where=or_(CredentialHealth.claimed_until.is_(None), CredentialHealth.claimed_until < now),
    ).returning(CredentialHealth.id)
    claimed = db.execute(stmt).scalar()
    db.commit()
    return claimed is not None


# ------------------------------------------------------------------------------------ one check
@dataclass
class Snapshot:
    generation: int
    token: str
    name: str | None
    auth_mode: str | None = None
    stored_expiry: datetime | None = None


def check_target(session_factory, settings: Settings, factories: Factories, target: Target, *, now: datetime | None = None) -> str:
    now = now or utcnow()
    with session_factory() as db:
        if not claim(db, target, now):
            return "claimed_elsewhere"
        bind_workspace(db, target.workspace_id)  # before any credential is read
        if is_demo_workspace(db, target.workspace_id):  # the worker re-checks the policy itself
            _release(db, target, now, next_check=None)
            return "demo_workspace"
        try:
            snap = _snapshot(db, settings, factories, target)
        except TokenDecryptError:
            snap = None
            unreadable = True
        else:
            unreadable = False
        if snap is None and not unreadable:
            _release(db, target, now, next_check=None)
            return "skipped"
        db.commit()  # no lock is held while Meta is called
    if unreadable:
        assessment = Assessment("invalid", "stored", error_code="token_unreadable")
        generation = None
    else:
        assert snap is not None
        assessment = _inspect(settings, factories, target, snap, now)
        generation = snap.generation
    with session_factory() as db:
        bind_workspace(db, target.workspace_id)
        connection = _lock(db, target)
        if connection is None or (generation is not None and _generation(target, connection) != generation) or not _eligible(target, connection):
            # Replaced, revoked or disconnected while Meta was asked: this answer describes another credential.
            _release(db, target, now, next_check=now)
            return "superseded"
        if generation is None:
            generation = _generation(target, connection)
        status = apply(db, settings, target, connection, assessment, generation=generation, name=snap.name if snap else _name(target, connection), now=now)
        db.commit()
        return status


def _snapshot(db: Session, settings: Settings, factories: Factories, target: Target) -> Snapshot | None:
    cipher = factories.cipher()
    if target.kind == "facebook_business":
        row = db.get(FacebookBusinessConnection, target.connection_id)
        if row is None or row.status != "connected" or not row.token_ciphertext or row.token_key_version is None:
            return None
        return Snapshot(row.credential_generation or 0, cipher.decrypt(row.token_ciphertext, row.token_key_version), None)
    if target.kind == "facebook_page":
        page = db.get(FacebookPage, target.connection_id)
        if page is None or page.status not in PAGE_CHECKED or not page.token_ciphertext or page.token_key_version is None:
            return None
        return Snapshot(page.credential_generation or 0, cipher.decrypt(page.token_ciphertext, page.token_key_version), page.name)
    connection = db.get(InstagramConnection, target.connection_id)
    if connection is None or connection.status not in IG_CHECKED:
        return None
    token = db.get(InstagramToken, connection.id)
    if token is None or not token.ciphertext:
        return None
    return Snapshot(connection.credential_generation or 0, cipher.decrypt(token.ciphertext, token.key_version), f"@{connection.username}",
                    auth_mode=connection.auth_mode, stored_expiry=token.expires_at)


def _inspect(settings: Settings, factories: Factories, target: Target, snap: Snapshot, now: datetime) -> Assessment:
    """Ask Meta. Any failure of the inspection call itself is ``unavailable``: never evidence against the credential."""
    from app.services.facebook.provider import FacebookError
    from app.services.instagram.provider import ProviderError

    try:
        if target.kind in ("facebook_business", "facebook_page"):
            client = factories.facebook()
            try:
                info = client.token_info(snap.token)
            finally:
                client.close()
            if not info:
                return Assessment("unavailable", "debug_token", error_code="bad_response")
            valid = info.get("is_valid") is True and str(info.get("app_id")) == str(settings.facebook_app_id)
            assessment = Assessment("valid" if valid else "invalid", "debug_token", expires_at=_ts(info.get("expires_at")),
                                    data_access_expires_at=_ts(info.get("data_access_expires_at")), info=info,
                                    error_code=None if valid else "token_invalid")
            if valid and target.kind == "facebook_page":
                from app.services.facebook.connections import missing_scopes

                scopes = [s for s in (info.get("scopes") or []) if isinstance(s, str)]
                missing = missing_scopes(settings, scopes)
                if missing:
                    assessment.status, assessment.missing, assessment.error_code = "insufficient_permissions", missing, "permission_missing"
            return assessment
        client = factories.instagram()
        try:
            if snap.auth_mode == "unified":
                client.use_flow("unified")
                info = client.inspect_token(snap.token)
                expires = datetime.fromtimestamp(info.expires_at, UTC) if info.expires_at else None
                if not info.is_valid:
                    return Assessment("invalid", "debug_token", expires_at=expires, error_code="token_invalid")
                return Assessment("valid", "debug_token", expires_at=expires, info={"scopes": list(info.scopes)})
            client.use_flow(snap.auth_mode)
            client.me(snap.token, ["user_id", "username"])  # Instagram Login: liveness probe (no token debugger)
            return Assessment("valid", "probe", expires_at=snap.stored_expiry)
        finally:
            client.close()
    except (FacebookError, ProviderError) as exc:
        kind = getattr(exc, "kind", "unavailable")
        if target.kind == "instagram" and snap.auth_mode != "unified":
            # The probe calls the API with the customer token itself: here a token rejection is the answer.
            if kind == "token_invalid":
                return Assessment("invalid", "probe", expires_at=snap.stored_expiry, error_code="token_invalid")
            if kind == "permission_denied":
                return Assessment("insufficient_permissions", "probe", expires_at=snap.stored_expiry, error_code="permission_denied")
        code = kind if kind in ("rate_limited", "unavailable", "bad_response") else "inspection_refused"
        return Assessment("unavailable", "debug_token" if target.kind != "instagram" or snap.auth_mode == "unified" else "probe",
                          error_code=code, retry_after=getattr(exc, "retry_after", None))
    except Exception as exc:  # noqa: BLE001 — a crash is not evidence against the credential; class only in logs
        logger.warning("credential check crashed kind=%s error=%s", target.kind, exc.__class__.__name__)
        return Assessment("unavailable", "debug_token", error_code="internal_error")


def _lock(db: Session, target: Target):
    model = {"facebook_business": FacebookBusinessConnection, "facebook_page": FacebookPage, "instagram": InstagramConnection}[target.kind]
    return db.get(model, target.connection_id, with_for_update=True, populate_existing=True)


def _generation(target: Target, connection) -> int:
    return connection.credential_generation or 0


def _eligible(target: Target, connection) -> bool:
    if target.kind == "instagram":
        return connection.status in IG_CHECKED
    if target.kind == "facebook_page":
        return connection.status in PAGE_CHECKED and connection.token_ciphertext is not None
    return connection.status == "connected" and connection.token_ciphertext is not None


def _name(target: Target, connection) -> str | None:
    if target.kind == "instagram":
        return f"@{connection.username}"
    return connection.name if target.kind == "facebook_page" else None


def _health(db: Session, target: Target) -> CredentialHealth:
    row = db.scalar(select(CredentialHealth).where(CredentialHealth.kind == target.kind, CredentialHealth.connection_id == target.connection_id)
                    .with_for_update())
    assert row is not None  # created by the claim
    return row


def _release(db: Session, target: Target, now: datetime, *, next_check: datetime | None) -> None:
    bind_workspace(db, target.workspace_id)
    row = _health(db, target)
    row.claimed_until = None
    row.next_check_at = next_check
    db.commit()


# ------------------------------------------------------------------------------------- apply
PLATFORM = {"instagram": "instagram", "facebook_page": "facebook", "facebook_business": "facebook_business"}


def apply(db: Session, settings: Settings, target: Target, connection, assessment: Assessment, *, generation: int, name: str | None,
          now: datetime) -> str:
    """Record the answer on the health row and, for confirmed problems, on the connection; notify on changes."""
    row = _health(db, target)
    row.claimed_until = None
    row.attempted_at = now
    interval = timedelta(hours=settings.credential_check_interval_hours)
    if assessment.status == "unavailable":
        if row.credential_generation != generation:  # nothing known about this (new) credential yet: drop the old answer
            row.checked_at = row.expires_at = row.data_access_expires_at = None
            row.missing_scopes, row.consecutive_failures = [], 0
        row.credential_generation = generation  # the backoff below applies to this credential (not re-due every tick)
        row.consecutive_failures = (row.consecutive_failures or 0) + 1
        wait = min(interval.total_seconds(), RETRY_BASE_SECONDS * (2 ** (row.consecutive_failures - 1)))
        if assessment.retry_after:
            wait = min(interval.total_seconds(), max(wait, float(assessment.retry_after)))
        row.status, row.error_code, row.method = "unavailable", assessment.error_code, assessment.method
        row.next_check_at = now + timedelta(seconds=wait)
        return "unavailable"

    previous = row.status if row.credential_generation == generation else "unknown"
    _refine(settings, target, connection, assessment)
    status = assessment.status
    effective = min((t for t in (assessment.expires_at, assessment.data_access_expires_at) if t is not None), default=None)
    if status == "valid" and effective is not None:
        if effective <= now:
            status, assessment.error_code = "invalid", "token_expired"
        elif effective - now <= timedelta(days=expiry_days(db)):
            status = "expiring"
    row.status, row.method, row.error_code = status, assessment.method, assessment.error_code
    row.checked_at, row.consecutive_failures, row.credential_generation = now, 0, generation
    row.expires_at, row.data_access_expires_at = assessment.expires_at, assessment.data_access_expires_at
    row.missing_scopes = list(assessment.missing)
    row.next_check_at = now + interval

    platform = PLATFORM[target.kind]
    if target.kind == "facebook_business":
        _apply_business(db, connection, assessment, status)
    elif target.kind == "facebook_page":
        _apply_page(connection, assessment, status)
    else:
        _apply_instagram(connection, assessment, status)

    if status == "invalid" and previous != "invalid":
        notification_events.reauth_required(db, platform=platform, connection_id=target.connection_id, name=name, now=now, generation=generation)
    elif status == "insufficient_permissions" and previous != "insufficient_permissions":
        if row.error_code == "grant_changed":
            notification_events.reauth_required(db, platform=platform, connection_id=target.connection_id, name=name, now=now, generation=generation)
        else:
            notification_events.permission_lost(db, platform=platform, connection_id=target.connection_id, name=name,
                                                missing=list(assessment.missing), generation=generation, now=now)
    elif status == "expiring" and effective is not None:
        notification_events.token_expiring(db, platform=platform, connection_id=target.connection_id, name=name, expires_at=effective,
                                           generation=generation, now=now)
    return status


def _refine(settings: Settings, target: Target, connection, assessment: Assessment) -> None:
    """Permission changes in a valid answer: lost scopes (or a changed business grant) mean a reconnect is needed."""
    if assessment.status != "valid" or not assessment.info:
        return
    if target.kind == "facebook_business":
        from app.services.facebook import business

        outcome, missing = business.assess(connection, settings, assessment.info)
        if outcome == "invalid":
            assessment.status, assessment.error_code = "invalid", "token_invalid"
        elif outcome != "valid":
            assessment.status, assessment.missing = "insufficient_permissions", missing
            assessment.error_code = "permission_missing" if outcome == "insufficient_permissions" else "grant_changed"
    elif target.kind == "instagram" and assessment.method == "debug_token":
        lost = sorted(set(connection.granted_scopes or []) - set(assessment.info.get("scopes") or []))
        if lost:
            assessment.status, assessment.missing, assessment.error_code = "insufficient_permissions", lost, "permission_missing"


def _apply_business(db: Session, row: FacebookBusinessConnection, assessment: Assessment, status: str) -> None:
    from app.services.facebook import business

    if status in ("valid", "expiring") and assessment.info:
        business.apply_expiry(row, assessment.info)  # only what Meta reported
    if status in RECONNECT and row.status != "expired":
        business.mark_expired(db, row)  # the existing rule: drops the token and its Page token, bumps the generation


def _apply_page(page: FacebookPage, assessment: Assessment, status: str) -> None:
    from app.services.facebook import connections as conn

    if status == "invalid" and page.status != "expired":
        conn.mark_expired(page)
    elif status == "insufficient_permissions" and page.status != "action_required":
        conn.mark_action_required(page, "Some Page permissions are no longer granted: " + ", ".join(assessment.missing) + ".")


def _apply_instagram(connection: InstagramConnection, assessment: Assessment, status: str) -> None:
    from app.services.instagram.connections import mark_needs_reauth

    if assessment.method == "debug_token" and status in ("valid", "expiring"):
        connection.token_expires_at = assessment.expires_at  # what Meta reported (None: no expiry)
    if status == "invalid" and connection.status != IgConnectionStatus.needs_reauth:
        mark_needs_reauth(connection, assessment.error_code or "token_invalid",
                          "Meta reports that this account's authorization is no longer valid. Reconnect it.")
    elif status == "insufficient_permissions" and connection.status != IgConnectionStatus.needs_reauth:
        mark_needs_reauth(connection, "permission_denied", "A permission NADIA needs is no longer granted. Reconnect the account.")


# ------------------------------------------------------------------------------------- read side
def _iso(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


def health_out(row: CredentialHealth | None) -> dict:
    """API view (no token, no provider payload). Unknown expiry stays null; it is never shown as expired."""
    if row is None:
        return {"status": "unknown", "checkedAt": None, "attemptedAt": None, "expiresAt": None, "dataAccessExpiresAt": None,
                "missingScopes": [], "errorCode": None, "method": None, "nextCheckAt": None}
    return {"status": row.status, "checkedAt": _iso(row.checked_at), "attemptedAt": _iso(row.attempted_at), "expiresAt": _iso(row.expires_at),
            "dataAccessExpiresAt": _iso(row.data_access_expires_at), "missingScopes": list(row.missing_scopes or []), "errorCode": row.error_code,
            "method": row.method, "nextCheckAt": _iso(row.next_check_at)}


def health_for(db: Session, kind: str, generations: dict[str, int | None]) -> dict[str, dict]:
    """Health views for connections of the bound workspace, keyed by connection id: ``generations`` maps each id to the
    connection's current ``credential_generation``. No row, or a row whose answer describes an earlier credential (the
    connection was reconnected since), reads ``unknown``: an old verdict is never shown for a new credential."""
    ids = list(generations)
    rows = {r.connection_id: r for r in db.scalars(select(CredentialHealth).where(CredentialHealth.kind == kind,
                                                                                 CredentialHealth.connection_id.in_(ids)))} if ids else {}

    def current(row: CredentialHealth | None, generation: int | None) -> CredentialHealth | None:
        if row is None or row.credential_generation is None or generation is None:
            return row
        return row if row.credential_generation == generation else None

    return {i: health_out(current(rows.get(i), generations[i])) for i in ids}
