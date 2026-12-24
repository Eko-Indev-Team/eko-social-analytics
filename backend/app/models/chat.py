"""Chat with NADIA: questions the instant tier could not answer, waiting for (or answered by) Claude.

A row is created only when a question goes to Claude. The host bridge (``backend/scripts/nadia_chat_bridge.sh``) claims
waiting rows (``asking``), runs the Claude CLI once per question and hands the reply back (``answered`` / ``failed``).
The rows are also the chat's Claude budget: calls and tokens per rolling 24 hours and per 5 hours are counted from
``asked_at`` and the token columns, so rows are kept for two days (the question text and prompt are cleared once done).

Workspace-owned (tenant filter applies). ``question`` and ``prompt`` are redacted before they are stored: no emails,
phone or ID numbers, no team member names.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, WorkspaceOwned

CHAT_STATUSES = ("waiting", "asking", "answered", "failed")


class ChatQuestion(WorkspaceOwned, Base):
    __tablename__ = "chat_questions"
    __table_args__ = (
        CheckConstraint("status IN ('waiting', 'asking', 'answered', 'failed')", name="status_values"),
        Index("ix_chat_questions_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(16), server_default="waiting")
    lang: Mapped[str] = mapped_column(String(12), server_default="en")
    question: Mapped[str | None] = mapped_column(Text)
    prompt: Mapped[str | None] = mapped_column(Text)
    cache_key: Mapped[str] = mapped_column(String(64))
    context_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    answer: Mapped[dict[str, Any] | None] = mapped_column()
    model: Mapped[str | None] = mapped_column(String(120))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
