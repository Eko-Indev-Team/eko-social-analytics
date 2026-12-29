"""Messaging inbox (P1-1). Authenticated, tenant-scoped; Viewers have no access until D-4 (``messages:read``).

    GET  /messaging/status                                  messages:read  · flags and why replies may be unavailable
    GET  /messaging/conversations?platform=&unread=&page=&pageSize=   messages:read
    GET  /messaging/conversations/{id}                      messages:read  · history (oldest first) + reply window
    POST /messaging/conversations/{id}/read                 messages:read  · clear the unread count
    POST /messaging/conversations/{id}/messages             messages:reply · { text, idempotencyKey, origin } (human send)
    POST /messaging/conversations/{id}/draft                messages:reply · AI draft text (never sent; D-2 gate)
    GET  /messaging/import                                  messages:read  · the latest import of old conversations
    POST /messaging/import                                  messages:reply · queue an import of old conversations (reads only)

Every send check lives in ``services.messaging.send``; this module only maps HTTP to it.
"""

from __future__ import annotations

import time
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request
from sqlalchemy import func, select

from app.ai.errors import AIError
from app.ai.service import AIGateway
from app.api.deps import DB, Ctx, commit, require
from app.core.errors import ApiError, NotFoundError
from app.models import Conversation, Message, MessageAttachment
from app.schemas import messaging as s
from app.services.common import utcnow
from app.services.demo_policy import integration_read_only, is_demo_workspace
from app.services.facebook.provider import FacebookClient
from app.services.instagram.crypto import TokenCipher
from app.services.instagram.provider import InstagramClient
from app.services.messaging import drafts, history, send
from app.services.messaging.window import reply_window

router = APIRouter(prefix="/messaging", tags=["messaging"])

ConversationId = Annotated[str, Path(min_length=6, max_length=64, pattern=r"^mcv_[a-f0-9]+$")]


class AIDraftUnavailable(ApiError):
    status_code = 409
    code = "ai_draft_unavailable"


def _settings(request: Request):
    return request.app.state.settings


def _conversation_out(conv: Conversation, settings, now) -> s.ConversationOut:
    w = reply_window(conv, settings, now)
    return s.ConversationOut(id=conv.id, platform=conv.platform, account_ref=conv.account_ref, participant_name=conv.participant_name,
                             last_message_at=conv.last_message_at, last_inbound_at=conv.last_inbound_at, unread_count=conv.unread_count or 0,
                             window=s.ReplyWindowOut(open=w.open, tag=w.tag, ends_at=w.ends_at, reason=w.reason))


def _message_out(m: Message, kinds: list[str]) -> s.MessageOut:
    return s.MessageOut(id=m.id, direction=m.direction, origin=m.origin, text=m.text, status=m.status, sent_at=m.sent_at,
                        message_tag=m.message_tag, failure_code=m.failure_code, failure_message=m.failure_message,
                        has_attachments=m.has_attachments, attachment_types=kinds)


def _get(db, conversation_id: str) -> Conversation:
    conv = db.get(Conversation, conversation_id)  # tenant-scoped: another workspace's id is not found
    if conv is None:
        raise NotFoundError("Conversation", conversation_id)
    return conv


def _ai_reason(settings) -> str | None:
    if not settings.ai_enabled:
        return "ai_disabled"
    if not settings.ai_customer_data_approved:
        return "processing_not_approved"
    return None


@router.get("/status", response_model=s.MessagingStatusOut, summary="Is messaging enabled, and can this workspace reply?")
def messaging_status(request: Request, db: DB, ctx: Ctx, _perm=require("messages:read")):
    settings = _settings(request)
    read_only, demo = integration_read_only(), is_demo_workspace(db, ctx.workspace_id)
    reason = _ai_reason(settings)
    return s.MessagingStatusOut(enabled=settings.messaging_enabled, read_only=read_only, demo_workspace=demo,
                                human_agent_approved=settings.messaging_human_agent_approved,
                                ai_drafts_available=settings.messaging_enabled and reason is None, ai_drafts_reason=reason,
                                can_reply=settings.messaging_enabled and not read_only and not demo and ctx.can("messages:reply"))


@router.get("/conversations", response_model=s.ConversationPageOut, summary="Conversations, most recent first")
def list_conversations(request: Request, db: DB, platform: Literal["facebook", "instagram"] | None = None, unread: bool = False,
                       page: int = Query(1, ge=1, le=10_000), page_size: int = Query(25, alias="pageSize", ge=1, le=100),
                       _perm=require("messages:read")):
    where = []
    if platform:
        where.append(Conversation.platform == platform)
    if unread:
        where.append(Conversation.unread_count > 0)
    total = db.scalar(select(func.count()).select_from(Conversation).where(*where)) or 0
    unread_total = db.scalar(select(func.coalesce(func.sum(Conversation.unread_count), 0)).select_from(Conversation)) or 0
    rows = db.scalars(select(Conversation).where(*where).order_by(Conversation.last_message_at.desc().nulls_last(), Conversation.id)
                      .offset((page - 1) * page_size).limit(page_size))
    now = utcnow()
    return s.ConversationPageOut(items=[_conversation_out(c, _settings(request), now) for c in rows], total=total,
                                 unread_total=int(unread_total), page=page, page_size=page_size)


@router.get("/conversations/{conversation_id}", response_model=s.ConversationDetailOut, summary="One conversation's history")
def get_conversation(request: Request, db: DB, conversation_id: ConversationId, _perm=require("messages:read")):
    conv = _get(db, conversation_id)
    messages = list(db.scalars(select(Message).where(Message.conversation_id == conv.id).order_by(Message.sent_at, Message.id).limit(500)))
    kinds: dict[str, list[str]] = {}
    if any(m.has_attachments for m in messages):
        for att in db.scalars(select(MessageAttachment).where(MessageAttachment.message_id.in_([m.id for m in messages if m.has_attachments]))):
            kinds.setdefault(att.message_id, []).append(att.attachment_type)
    return s.ConversationDetailOut(conversation=_conversation_out(conv, _settings(request), utcnow()),
                                   messages=[_message_out(m, kinds.get(m.id, [])) for m in messages])


@router.post("/conversations/{conversation_id}/read", response_model=s.ConversationOut, summary="Mark the conversation read")
def mark_read(request: Request, db: DB, conversation_id: ConversationId, _perm=require("messages:read")):
    conv = _get(db, conversation_id)
    conv.unread_count = 0
    return commit(db, _conversation_out(conv, _settings(request), utcnow()))


@router.post("/conversations/{conversation_id}/messages", response_model=s.SendOut, summary="Send a reply (explicit human action)")
def send_message(request: Request, db: DB, ctx: Ctx, conversation_id: ConversationId, body: s.SendIn, _perm=require("messages:reply")):
    settings = _settings(request)
    conv = _get(db, conversation_id)
    transport = getattr(request.app.state, "messaging_transport", None)
    sleep = getattr(request.app.state, "messaging_sleep", None) or time.sleep
    message = send.send_reply(
        db, settings, lambda: TokenCipher.from_settings(settings), conv, text=body.text,
        idempotency_key=body.idempotency_key, member_id=ctx.member_id, origin=body.origin,
        facebook_client=lambda: FacebookClient(settings, transport=transport, sleep=sleep),
        instagram_client=lambda: InstagramClient(settings, transport=transport, sleep=sleep))
    kinds = [a.attachment_type for a in db.scalars(select(MessageAttachment).where(MessageAttachment.message_id == message.id))]
    return commit(db, s.SendOut(message=_message_out(message, kinds), conversation=_conversation_out(conv, settings, utcnow())))


@router.post("/conversations/{conversation_id}/draft", response_model=s.DraftOut, summary="AI draft for a person to review (never sent)")
def draft(request: Request, db: DB, ctx: Ctx, conversation_id: ConversationId, _perm=require("messages:reply")):
    settings = _settings(request)
    conv = _get(db, conversation_id)
    send.ensure_enabled(settings)
    factory = getattr(request.app.state, "messaging_ai_provider_factory", None)
    gateway = AIGateway(settings, db, ctx.workspace_id, provider_factory=factory)
    try:
        out = drafts.draft_reply(db, settings, gateway, conv)
    except AIError as exc:
        raise AIDraftUnavailable(exc.safe_message, details={"reason": exc.category}) from None
    finally:
        gateway.close()
    return commit(db, s.DraftOut(**{"text": out["text"], "uncertainty": out["uncertainty"],
                                    "injection_suspected": out["injectionSuspected"], "requires_human_send": True}))


def _import_out(run, *, deduplicated: bool = False) -> s.ImportStatusOut:
    return s.ImportStatusOut(run=None if run is None else s.ImportRunOut.model_validate(
        {"id": run.id, "status": run.status, "queuedAt": run.queued_at, "startedAt": run.started_at, "finishedAt": run.finished_at,
         "counts": run.counts or {}, "errorCode": run.error_code, "errorMessage": run.error_message}), deduplicated=deduplicated)


@router.get("/import", response_model=s.ImportStatusOut, summary="The latest import of old conversations")
def import_status(db: DB, ctx: Ctx, _perm=require("messages:read")):
    return _import_out(history.latest(db, ctx.workspace_id))


@router.post("/import", response_model=s.ImportStatusOut, status_code=202,
             summary="Import old conversations from Meta (reads only; a queued or running import is returned instead)")
def start_import(request: Request, db: DB, ctx: Ctx, _perm=require("messages:reply")):
    settings = _settings(request)
    history.ensure_allowed(db, settings, ctx.workspace_id)
    dispatcher = getattr(request.app.state, "job_dispatcher", None)
    if dispatcher is None:
        raise history.ImportUnavailableError()
    result = history.enqueue(db, settings, ctx.workspace_id, member_id=ctx.member_id)
    db.commit()
    if result.created:
        dispatcher(result.run.id, 0.0)
    return _import_out(result.run, deduplicated=not result.created)
