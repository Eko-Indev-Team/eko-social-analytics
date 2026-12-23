"""``/chat`` — Chat with NADIA (floating chat in the top bar).

GET  /chat/summary          welcome screen: live numbers, suggestions, Claude availability   (``read``)
POST /chat/ask              answer instantly, or queue for Claude (returns ``question_id``)   (``read``)
GET  /chat/questions/{id}   poll a Claude question (only the person who asked can see it)     (``read``)
POST /chat/confirm          perform a confirmed action from a confirm card; the action keeps the page's own
                            permission (agents on/off: ``settings:manage``) and is audited
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field

from app.api.deps import DB, Ctx, commit, require
from app.chat import service
from app.schemas.inputs import StrictInput

router = APIRouter(prefix="/chat", tags=["chat"])


class AskIn(StrictInput):
    question: str = Field(min_length=1, max_length=600)


class ActionIn(StrictInput):
    kind: Literal["agent_toggle"]
    key: str = Field(max_length=48)
    enabled: bool
    lang: Literal["en", "hinglish", "hi"] | None = None


class ConfirmIn(StrictInput):
    action: ActionIn


@router.get("/summary", summary="Chat welcome screen: live numbers, suggestions and Claude availability")
def chat_summary(request: Request, db: DB, ctx: Ctx, _perm=require("read")) -> dict[str, Any]:
    return commit(db, service.summary(db, request.app.state.settings, ctx))


@router.post("/ask", summary="Ask NADIA: instant answer from live data, or a queued Claude question")
def chat_ask(body: AskIn, request: Request, db: DB, ctx: Ctx, _perm=require("read")) -> dict[str, Any]:
    return commit(db, service.ask(db, request.app.state.settings, ctx, body.question))


@router.get("/questions/{question_id}", summary="Poll a question sent to Claude")
def chat_question(question_id: str, request: Request, db: DB, ctx: Ctx, _perm=require("read")) -> dict[str, Any]:
    return commit(db, service.question_status(db, request.app.state.settings, ctx, question_id))


@router.post("/confirm", summary="Perform the action of a confirm card (same permission and audit as the page)")
def chat_confirm(body: ConfirmIn, request: Request, db: DB, ctx: Ctx, _perm=require("read")) -> dict[str, Any]:
    return commit(db, service.confirm(db, request.app.state.settings, ctx, body.action.model_dump()))
