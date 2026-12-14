"""Credential lifecycle (P1-20, X-5, SYNC-1): credential generations beyond Instagram, credential health, durable
Facebook Page sync jobs, and an ``unresolved`` Ad Studio outcome.

Additive and backward compatible. Existing connections keep their encrypted tokens and need no reconnect:
``credential_generation`` starts at 0 and ``credential_attempt_at`` at NULL (treated as "older than any new
attempt"). Health rows are created by the first scheduled check (until then the status is ``unknown``).

Downgrade
---------
* ``facebook_sync_jobs`` is dropped: queued or running Facebook syncs are forgotten (the old release dispatches Page
  syncs directly again; nothing else is lost: synced posts and insights live in their own tables).
* ``credential_health`` is dropped: the old release has no health view; the next upgrade re-checks every credential.
* The generation / attempt columns are dropped: the old release's own (weaker) races return.
* **Refused while any Ad Studio draft is ``unresolved``** (Meta never confirmed a write: it may have been applied, and
  the ad may even be running). The old release has no such state: it would have to call it ``failed`` (a retryable-
  looking failure) or ``built`` (activatable), and either would lose the fact that the outcome is unknown. The downgrade
  raises before changing anything; the database, the drafts and their ``result.unresolved`` evidence stay intact.
  Procedure (docs/OPERATIONS.md): stay on this release, reconcile each draft in Meta Ads Manager, record the verified
  outcome, and only then downgrade. Nothing here resends, pauses or activates anything on Meta.
* Notification tables and the holding tables of ``f3b8d1a6c2e4`` are not touched (their privacy guarantees hold).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7c3e9d1f5b2"
down_revision = "f3b8d1a6c2e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("facebook_pages", sa.Column("credential_generation", sa.Integer(), server_default="0", nullable=False))
    op.add_column("facebook_pages", sa.Column("credential_attempt_at", sa.DateTime(timezone=True)))
    op.add_column("facebook_business_connections", sa.Column("credential_attempt_at", sa.DateTime(timezone=True)))
    op.add_column("instagram_connections", sa.Column("credential_attempt_at", sa.DateTime(timezone=True)))
    op.add_column("ads_sync_runs", sa.Column("credential_generation", sa.Integer()))

    op.drop_constraint(op.f("ck_ads_studio_drafts_status_values"), "ads_studio_drafts", type_="check")
    op.create_check_constraint("status_values", "ads_studio_drafts", "status IN ('draft', 'built', 'active', 'failed', 'unresolved')")

    op.create_table(
        "facebook_sync_jobs",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("page_id", sa.String(64), nullable=False),
        sa.Column("credential_generation", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("triggered_by_member_id", sa.String(80)),
        sa.Column("include_insights", sa.Boolean()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default="3", nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("claim_token", sa.Integer(), server_default="0", nullable=False),
        sa.Column("dispatch_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True)),
        sa.Column("error_category", sa.String(64)),
        sa.Column("error_message", sa.Text()),
        sa.Column("counts", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("workspace_id", sa.String(64), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'retrying', 'succeeded', 'failed', 'cancelled', 'stale')",
                           name=op.f("ck_facebook_sync_jobs_status_values")),
        sa.CheckConstraint("trigger IN ('manual', 'sync_all', 'scheduled', 'agent', 'connect', 'webhook')", name=op.f("ck_facebook_sync_jobs_trigger_values")),
        sa.ForeignKeyConstraint(["page_id"], ["facebook_pages.id"], name=op.f("fk_facebook_sync_jobs_page_id_facebook_pages"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["triggered_by_member_id"], ["team_members.id"],
                                name=op.f("fk_facebook_sync_jobs_triggered_by_member_id_team_members"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_facebook_sync_jobs_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facebook_sync_jobs")),
    )
    op.create_index("uq_facebook_sync_jobs_one_active", "facebook_sync_jobs", ["page_id"], unique=True,
                    postgresql_where=sa.text("status IN ('queued', 'running', 'retrying')"))
    op.create_index("ix_facebook_sync_jobs_status_due", "facebook_sync_jobs", ["status", "next_retry_at"])
    op.create_index("ix_facebook_sync_jobs_page_queued", "facebook_sync_jobs", ["page_id", "queued_at"])
    op.create_index(op.f("ix_facebook_sync_jobs_workspace_id"), "facebook_sync_jobs", ["workspace_id"])

    op.create_table(
        "credential_health",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("connection_id", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), server_default="unknown", nullable=False),
        sa.Column("method", sa.String(24)),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("attempted_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("data_access_expires_at", sa.DateTime(timezone=True)),
        sa.Column("missing_scopes", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("error_code", sa.String(64)),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_check_at", sa.DateTime(timezone=True)),
        sa.Column("claimed_until", sa.DateTime(timezone=True)),
        sa.Column("credential_generation", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("workspace_id", sa.String(64), nullable=False),
        sa.CheckConstraint("kind IN ('instagram', 'facebook_page', 'facebook_business')", name=op.f("ck_credential_health_kind_values")),
        sa.CheckConstraint("status IN ('unknown', 'valid', 'expiring', 'invalid', 'insufficient_permissions', 'unavailable')",
                           name=op.f("ck_credential_health_status_values")),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_credential_health_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credential_health")),
        sa.UniqueConstraint("kind", "connection_id", name=op.f("uq_credential_health_kind_connection_id")),
    )
    op.create_index("ix_credential_health_due", "credential_health", ["next_check_at"])
    op.create_index(op.f("ix_credential_health_workspace_id"), "credential_health", ["workspace_id"])


class UnresolvedAdOperations(RuntimeError):
    """Raised by the downgrade while unresolved Ad Studio operations exist (see the module docstring)."""


def refuse_while_unresolved() -> None:
    rows = op.get_bind().execute(sa.text(
        "SELECT id, workspace_id FROM ads_studio_drafts WHERE status = 'unresolved' ORDER BY workspace_id, id LIMIT 50")).all()
    if rows:
        listed = ", ".join(f"{r.id} (workspace {r.workspace_id})" for r in rows)
        raise UnresolvedAdOperations(
            f"Refusing to downgrade below a7c3e9d1f5b2: {len(rows)}{'+' if len(rows) == 50 else ''} Ad Studio draft(s) have an "
            f"unresolved Meta outcome: {listed}. The older release cannot represent an unknown outcome and could present it "
            "as retryable or activatable. Nothing was changed. Reconcile each draft in Meta Ads Manager and record the verified "
            "outcome (docs/OPERATIONS.md, 'Rolling back past the credential lifecycle migration'), then retry the downgrade.")


def downgrade() -> None:
    refuse_while_unresolved()  # first, before any change
    op.drop_index(op.f("ix_credential_health_workspace_id"), table_name="credential_health")
    op.drop_index("ix_credential_health_due", table_name="credential_health")
    op.drop_table("credential_health")
    op.drop_index(op.f("ix_facebook_sync_jobs_workspace_id"), table_name="facebook_sync_jobs")
    op.drop_index("ix_facebook_sync_jobs_page_queued", table_name="facebook_sync_jobs")
    op.drop_index("ix_facebook_sync_jobs_status_due", table_name="facebook_sync_jobs")
    op.drop_index("uq_facebook_sync_jobs_one_active", table_name="facebook_sync_jobs")
    op.drop_table("facebook_sync_jobs")

    # No 'unresolved' row can exist here (refused above), so the narrower constraint below holds without rewriting rows.
    op.drop_constraint(op.f("ck_ads_studio_drafts_status_values"), "ads_studio_drafts", type_="check")
    op.create_check_constraint("status_values", "ads_studio_drafts", "status IN ('draft', 'built', 'active', 'failed')")

    op.drop_column("ads_sync_runs", "credential_generation")
    op.drop_column("instagram_connections", "credential_attempt_at")
    op.drop_column("facebook_business_connections", "credential_attempt_at")
    op.drop_column("facebook_pages", "credential_attempt_at")
    op.drop_column("facebook_pages", "credential_generation")
