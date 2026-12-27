"""Messenger / Instagram Direct webhook handlers (P1-1).

The webhook log row holds only the message id, kind and echo flag (``intake._sanitize_messaging``): never text or
sender / recipient ids. With ``MESSAGING_ENABLED`` off (default) a message event is matched to its connection and
recorded (``messaging_not_enabled``), exactly as before. With it on, the worker fetches the message by its id with the
connected Page's / Instagram account's own token (``GET /<MESSAGE_ID>``) and stores it once
(``messaging.store.store_fetched``; unique per workspace + mid, so a redelivery or a replay stores nothing new).
A Page id or Instagram account id alone never authorizes storage: only connections in NADIA are processed.
"""

from __future__ import annotations

from sqlalchemy import select

from app.core.tenancy import bind_workspace
from app.models import FacebookPage, InstagramConnection, InstagramToken
from app.models.enums import IgConnectionStatus
from app.services.common import utcnow
from app.services.facebook import connections as fb_conn
from app.services.facebook.provider import FacebookClient, FacebookError
from app.services.instagram.crypto import TokenCipher, TokenDecryptError
from app.services.instagram.provider import InstagramClient, ProviderError
from app.services.messaging.store import store_fetched

from .processing import Context, Outcome, PermanentFailure, RetryLater


def _cipher(ctx: Context) -> TokenCipher:
    return (ctx.clients.get("cipher") or (lambda: TokenCipher.from_settings(ctx.settings)))()


def _raise_for(exc: ProviderError) -> Outcome:
    if exc.kind == "not_found":
        return Outcome("ignored", "message_not_found")
    if exc.kind == "token_invalid":
        raise PermanentFailure("token_expired", "Meta rejected the connection's token; reconnect it.") from None
    if exc.kind == "rate_limited":
        raise RetryLater("rate_limited", exc.safe_message, retry_after=exc.retry_after or 300) from None
    if exc.kind in ("unavailable", "bad_response"):
        raise RetryLater("provider_unavailable", exc.safe_message) from None
    if exc.kind == "permission_denied":
        raise PermanentFailure("permission_denied", "The token cannot read messages (pages_messaging / "
                                                    "instagram_business_manage_messages not granted).") from None
    raise PermanentFailure("meta_error", exc.safe_message) from None


def _message_id(ctx: Context) -> str | None:
    mid = (ctx.event.payload or {}).get("mid")
    return mid if isinstance(mid, str) and mid else None


def handle_page_message(ctx: Context) -> Outcome:
    pages = [] if not ctx.event.account_id else list(ctx.db.scalars(select(FacebookPage).where(
        FacebookPage.page_id == ctx.event.account_id, FacebookPage.status.in_(fb_conn.ACTIVE_STATUSES)).order_by(FacebookPage.id)))
    if not pages:
        return Outcome("ignored", "unknown_account")
    if not ctx.settings.messaging_enabled:
        return Outcome("ignored", "messaging_not_enabled", pages[0].workspace_id)
    mid = _message_id(ctx)
    if mid is None:
        return Outcome("ignored", "message_unaddressed", pages[0].workspace_id)
    codes = []
    for page in pages:
        bind_workspace(ctx.db, page.workspace_id)
        try:
            token = fb_conn.page_token(_cipher(ctx), page)
        except Exception:  # noqa: BLE001 — missing key / nothing stored: a retry cannot fix it
            raise PermanentFailure("token_missing", "The connected Page's token could not be read; reconnect the Page.") from None
        factory = ctx.clients.get("facebook")
        client = factory(ctx.settings) if factory else FacebookClient(ctx.settings)
        try:
            graph = client.message(token, mid)
        except FacebookError as exc:
            outcome = _raise_for(exc)
            codes.append(outcome.code)
            continue
        finally:
            client.close()
        codes.append(store_fetched(ctx.db, workspace_id=page.workspace_id, platform="facebook", account_ref=page.id,
                                   account_external_id=page.page_id, graph=graph, now=utcnow()))
    status = "processed" if any(c in ("message_saved", "echo_saved") for c in codes) else "ignored"
    return Outcome(status, codes[0], pages[0].workspace_id)


def handle_instagram_message(ctx: Context) -> Outcome:
    connections = [] if not ctx.event.account_id else list(ctx.db.scalars(select(InstagramConnection).where(
        InstagramConnection.ig_user_id == ctx.event.account_id, InstagramConnection.status != IgConnectionStatus.disconnected)
        .order_by(InstagramConnection.id)))
    if not connections:
        return Outcome("ignored", "unknown_account")
    if not ctx.settings.messaging_enabled or ctx.event.field != "messages":
        return Outcome("ignored", "messaging_not_enabled", connections[0].workspace_id)
    mid = _message_id(ctx)
    if mid is None:
        return Outcome("ignored", "message_unaddressed", connections[0].workspace_id)
    codes = []
    for connection in connections:
        if connection.status != IgConnectionStatus.connected:
            codes.append("connection_needs_reauth")  # a revoked token is never used again
            continue
        bind_workspace(ctx.db, connection.workspace_id)
        row = ctx.db.get(InstagramToken, connection.id)
        try:
            if row is None:
                raise TokenDecryptError("no token")
            token = _cipher(ctx).decrypt(row.ciphertext, row.key_version)
        except Exception:  # noqa: BLE001
            raise PermanentFailure("token_missing", "The Instagram token could not be read; reconnect the account.") from None
        factory = ctx.clients.get("instagram")
        client = factory(ctx.settings) if factory else InstagramClient(ctx.settings)
        try:
            graph = client.use_flow(connection.auth_mode).message(token, mid)
        except ProviderError as exc:
            codes.append(_raise_for(exc).code)
            continue
        finally:
            client.close()
        codes.append(store_fetched(ctx.db, workspace_id=connection.workspace_id, platform="instagram", account_ref=connection.id,
                                   account_external_id=connection.ig_user_id, graph=graph, now=utcnow()))
    status = "processed" if any(c in ("message_saved", "echo_saved") for c in codes) else "ignored"
    return Outcome(status, codes[0], connections[0].workspace_id)
