"""messaging_inbox (P1-1)

Workspace-owned Messenger / Instagram Direct conversations, messages and attachment types. Additive only: no existing
table changes. Messages are stored only when MESSAGING_ENABLED is on (default off), so on deploy these tables stay empty.
Downgrade drops the three tables.

Revision ID: a3d5f7b9c1e2
Revises: f2c4a6b8d0e1
Create Date: 2026-12-22 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a3d5f7b9c1e2'
down_revision: Union[str, None] = 'f2c4a6b8d0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ws(table: str) -> sa.Column:
    return sa.Column("workspace_id", sa.String(64), sa.ForeignKey("workspaces.id", ondelete="CASCADE",
                                                                  name=op.f(f"fk_{table}_workspace_id_workspaces")), nullable=False)


def _stamps() -> list[sa.Column]:
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())]


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("account_ref", sa.String(64), nullable=False),
        sa.Column("account_external_id", sa.String(64), nullable=False),
        sa.Column("participant_id", sa.String(64), nullable=False),
        sa.Column("participant_name", sa.String(200), nullable=True),
        sa.Column("last_inbound_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unread_count", sa.Integer(), nullable=False, server_default="0"),
        _ws("conversations"),
        *_stamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint("workspace_id", "platform", "account_external_id", "participant_id",
                            name=op.f("uq_conversations_workspace_id_platform_account_external_id_participant_id")),
        sa.CheckConstraint("platform IN ('facebook', 'instagram')", name=op.f("ck_conversations_platform_values")),
    )
    op.create_index(op.f("ix_conversations_workspace_id"), "conversations", ["workspace_id"])
    op.create_index("ix_conversations_workspace_last_message", "conversations", ["workspace_id", "last_message_at"])

    op.create_table(
        "messages",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("conversation_id", sa.String(64), sa.ForeignKey("conversations.id", ondelete="CASCADE",
                                                                  name=op.f("fk_messages_conversation_id_conversations")), nullable=False),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("provider_message_id", sa.String(200), nullable=True),
        sa.Column("direction", sa.String(16), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idempotency_key", sa.String(80), nullable=True),
        sa.Column("sent_by_member_id", sa.String(80), sa.ForeignKey("team_members.id", ondelete="SET NULL",
                                                                    name=op.f("fk_messages_sent_by_member_id_team_members")), nullable=True),
        sa.Column("message_tag", sa.String(32), nullable=True),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("has_attachments", sa.Boolean(), nullable=False, server_default="false"),
        _ws("messages"),
        *_stamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
        sa.UniqueConstraint("workspace_id", "platform", "provider_message_id",
                            name=op.f("uq_messages_workspace_id_platform_provider_message_id")),
        sa.UniqueConstraint("workspace_id", "idempotency_key", name=op.f("uq_messages_workspace_id_idempotency_key")),
        sa.CheckConstraint("platform IN ('facebook', 'instagram')", name=op.f("ck_messages_platform_values")),
        sa.CheckConstraint("direction IN ('inbound', 'outbound')", name=op.f("ck_messages_direction_values")),
        sa.CheckConstraint("status IN ('received', 'sending', 'sent', 'failed', 'unknown')", name=op.f("ck_messages_status_values")),
        sa.CheckConstraint("origin IN ('customer', 'staff', 'ai_draft', 'page_echo')", name=op.f("ck_messages_origin_values")),
    )
    op.create_index(op.f("ix_messages_workspace_id"), "messages", ["workspace_id"])
    op.create_index("ix_messages_conversation_sent", "messages", ["conversation_id", "sent_at"])

    op.create_table(
        "message_attachments",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("message_id", sa.String(64), sa.ForeignKey("messages.id", ondelete="CASCADE",
                                                             name=op.f("fk_message_attachments_message_id_messages")), nullable=False),
        sa.Column("attachment_type", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _ws("message_attachments"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_attachments")),
    )
    op.create_index(op.f("ix_message_attachments_workspace_id"), "message_attachments", ["workspace_id"])
    op.create_index(op.f("ix_message_attachments_message_id"), "message_attachments", ["message_id"])


def downgrade() -> None:
    op.drop_table("message_attachments")
    op.drop_table("messages")
    op.drop_table("conversations")
