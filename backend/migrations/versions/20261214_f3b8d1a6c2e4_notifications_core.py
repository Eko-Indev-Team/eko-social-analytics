"""Core notification service (P2-2): per-recipient notifications, idempotent events, member preferences, e-mail deliveries.

Additive. Existing notification rows are kept as they are: they have no recipient (shared by the workspace, exactly as
before) and no event key. Two categories are added (``security``, ``system``); the CHECK constraint is widened.

Downgrade is privacy-preserving, not a plain reversal
------------------------------------------------------
The old schema has no recipient column, so a personal notification left in ``notifications`` would become readable by
the whole workspace. Downgrade therefore never does that and never silently deletes them:

* personal rows (``recipient_member_id`` set), member preferences and e-mail delivery records are **moved** into
  holding tables (created only when there are such rows) (``notification_rollback_personal``, ``notification_rollback_preferences``,
  ``notification_rollback_deliveries``) that no route of the old application reads; only the shared (legacy / seed)
  rows stay in ``notifications``;
* shared rows using a category the old schema does not know (``security``, ``system``) are moved to ``account``. This
  is the one lossy change, and it touches shared rows only (no producer writes shared security rows);
* re-upgrading restores the held rows and drops the holding tables. Rows whose member or workspace was deleted in the
  meantime are discarded, as ``ON DELETE CASCADE`` would have done; e-mails that were still queued are closed as
  ``failed`` (``rolled_back``), never sent late.

If a rollback becomes permanent, take an approved backup first, then drop the three holding tables explicitly (they
hold private notification text). See docs/OPERATIONS.md.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f3b8d1a6c2e4"
down_revision = "e7a1c3b5d9f2"
branch_labels = None
depends_on = None

OLD_CATEGORIES = ("campaigns", "leads", "content", "account", "ai", "reports")
NEW_CATEGORIES = OLD_CATEGORIES + ("security", "system")


HOLD = {"notifications": "notification_rollback_personal", "notification_preferences": "notification_rollback_preferences",
        "notification_deliveries": "notification_rollback_deliveries"}


def _category_check(values: tuple[str, ...]) -> str:
    return "category IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _hold(source: str, where: str = "true") -> None:
    """Copy rows into the holding table (created only when there is something to hold, appended to otherwise)."""
    target = HOLD[source]
    bind = op.get_bind()
    if not bind.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {source} WHERE {where})")).scalar():
        return  # nothing private to keep: a clean downgrade leaves no holding table behind
    op.execute(f"CREATE TABLE IF NOT EXISTS {target} AS SELECT * FROM {source} WHERE false")
    op.execute(f"INSERT INTO {target} SELECT * FROM {source} WHERE {where}")


def _restore(source: str, condition: str, *, overrides: dict[str, str] | None = None) -> None:
    """Move held rows back (only those whose parents still exist) and drop the holding table."""
    target = HOLD[source]
    bind = op.get_bind()
    if not sa.inspect(bind).has_table(target):
        return
    held = [c["name"] for c in sa.inspect(bind).get_columns(target)]
    current = {c["name"] for c in sa.inspect(bind).get_columns(source)}
    columns = [c for c in held if c in current]
    values = [(overrides or {}).get(c, f"h.{c}") for c in columns]
    op.execute(f"INSERT INTO {source} ({', '.join(columns)}) SELECT {', '.join(values)} FROM {target} h WHERE {condition} "
               "ON CONFLICT DO NOTHING")
    op.execute(f"DROP TABLE {target}")


def upgrade() -> None:
    op.drop_constraint(op.f("ck_notifications_notification_category"), "notifications", type_="check")
    op.create_check_constraint("notification_category", "notifications", _category_check(NEW_CATEGORIES))

    op.add_column("notifications", sa.Column("recipient_member_id", sa.String(80)))
    op.add_column("notifications", sa.Column("event_type", sa.String(80)))
    op.add_column("notifications", sa.Column("event_key", sa.String(200)))
    op.add_column("notifications", sa.Column("entity_type", sa.String(40)))
    op.add_column("notifications", sa.Column("entity_id", sa.String(120)))
    op.add_column("notifications", sa.Column("read_at", sa.DateTime(timezone=True)))
    op.create_foreign_key("fk_notifications_recipient_member_id_team_members", "notifications", "team_members",
                          ["recipient_member_id"], ["id"], ondelete="CASCADE")
    op.create_index("uq_notifications_event", "notifications", ["workspace_id", "recipient_member_id", "event_key"], unique=True,
                    postgresql_where=sa.text("event_key IS NOT NULL AND recipient_member_id IS NOT NULL"))
    op.create_index("ix_notifications_inbox", "notifications", ["workspace_id", "recipient_member_id", "read"])

    op.create_table(
        "notification_preferences",
        sa.Column("member_id", sa.String(80), nullable=False),
        sa.Column("categories", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("email_enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("workspace_id", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["member_id"], ["team_members.id"], name="fk_notification_preferences_member_id_team_members",
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name="fk_notification_preferences_workspace_id_workspaces",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("member_id", name="pk_notification_preferences"),
    )
    op.create_index("ix_notification_preferences_workspace_id", "notification_preferences", ["workspace_id"])

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.String(80), nullable=False),
        sa.Column("notification_id", sa.String(80), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("claimed_until", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(120)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("workspace_id", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("channel IN ('email')", name="ck_notification_deliveries_channel"),
        sa.CheckConstraint("status IN ('pending', 'sending', 'sent', 'failed')", name="ck_notification_deliveries_status"),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"], name="fk_notification_deliveries_notification_id_notifications",
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name="fk_notification_deliveries_workspace_id_workspaces",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_notification_deliveries"),
        sa.UniqueConstraint("notification_id", "channel", name="uq_notification_deliveries_notification_id_channel"),
    )
    op.create_index("ix_notification_deliveries_workspace_id", "notification_deliveries", ["workspace_id"])
    op.create_index("ix_notification_deliveries_due", "notification_deliveries", ["status", "next_attempt_at"])

    # After a privacy-preserving downgrade: put the held personal rows, preferences and deliveries back.
    _restore("notifications", "EXISTS (SELECT 1 FROM team_members m WHERE m.id = h.recipient_member_id AND m.workspace_id = h.workspace_id)")
    _restore("notification_preferences", "EXISTS (SELECT 1 FROM team_members m WHERE m.id = h.member_id AND m.workspace_id = h.workspace_id)")
    _restore("notification_deliveries", "EXISTS (SELECT 1 FROM notifications n WHERE n.id = h.notification_id)",
             overrides={"status": "CASE WHEN h.status IN ('pending', 'sending') THEN 'failed' ELSE h.status END",
                        "last_error": "CASE WHEN h.status IN ('pending', 'sending') THEN 'rolled_back' ELSE h.last_error END",
                        "claimed_until": "NULL"})


def downgrade() -> None:
    # Personal rows must never become shared: move them (and preferences / deliveries) to holding tables first.
    _hold("notification_deliveries")
    _hold("notification_preferences")
    _hold("notifications", "recipient_member_id IS NOT NULL")

    op.drop_index("ix_notification_deliveries_due", table_name="notification_deliveries")
    op.drop_index("ix_notification_deliveries_workspace_id", table_name="notification_deliveries")
    op.drop_table("notification_deliveries")
    op.drop_index("ix_notification_preferences_workspace_id", table_name="notification_preferences")
    op.drop_table("notification_preferences")

    op.drop_index("ix_notifications_inbox", table_name="notifications")
    op.drop_index("uq_notifications_event", table_name="notifications")
    op.drop_constraint("fk_notifications_recipient_member_id_team_members", "notifications", type_="foreignkey")
    op.execute("DELETE FROM notifications WHERE recipient_member_id IS NOT NULL")  # held above, never exposed as shared
    for column in ("read_at", "entity_id", "entity_type", "event_key", "event_type", "recipient_member_id"):
        op.drop_column("notifications", column)

    op.execute("UPDATE notifications SET category = 'account' WHERE category IN ('security', 'system')")  # shared rows only
    op.drop_constraint(op.f("ck_notifications_notification_category"), "notifications", type_="check")
    op.create_check_constraint("notification_category", "notifications", _category_check(OLD_CATEGORIES))
