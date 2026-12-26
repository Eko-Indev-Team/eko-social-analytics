"""Advertising safety and provider reconciliation (Unit 5: P0-1, P0-2, P0-3, ADS-R): the advertising operation journal
(``ads_operations``) and the workspace spending policy (``ads_spending_policies``, D-11).

Upgrade
-------
* Additive. Existing campaigns, drafts, credentials and connections are unchanged.
* **Unit 4 evidence is carried over, never lost.** Every Ad Studio draft that is ``unresolved`` (Meta never confirmed a
  write) gets a journal operation in ``reconciliation_required`` that copies its ``result.unresolved`` evidence and its
  known Meta ids. The draft keeps its status and its ``result.unresolved`` evidence. Drafts a person already resolved
  with the documented Unit 4 procedure (``result.manual_resolution``) get a ``manually_resolved`` operation that
  carries the person's statement. Nothing is resent, activated or paused.
* No spending policy is created: D-11 says no amount is invented, and without one nothing can start spending.
* If holding tables from an earlier downgrade exist (see below), they are restored instead of creating empty tables.

Downgrade
---------
* **Refused while any advertising operation is open** (``pending``, ``in_progress``, ``unknown`` or
  ``reconciliation_required``): the older release cannot represent an operation whose Meta outcome is unknown, and
  would present it as retryable or activatable. The downgrade raises before changing anything. Resolve each operation in
  NADIA (Ad Studio → the draft: "Check with Meta", or an Owner/Admin records the outcome verified in Ads Manager), then
  retry. (The Unit 4 guard in ``a7c3e9d1f5b2`` still refuses ``unresolved`` drafts one step further down.)
* Otherwise an empty table is dropped, and a table with rows is **renamed to a holding table** (``ads_operations_rollback_hold``,
  ``ads_spending_policies_rollback_hold``), not dropped, and their foreign keys are dropped (rows kept) so the older
  migrations below can still be downgraded. A later upgrade discards held rows of deleted workspaces, sets references to
  deleted drafts / members to NULL (what the keys would have done) and recreates the keys: the journal is audit evidence (who resolved what, from what
  evidence) and the spending limit is a person's decision. No route of the older release reads them. A later upgrade
  restores them. If the rollback is permanent, an operator drops them after an approved backup (docs/OPERATIONS.md).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b5d2f8a4c6e1"
down_revision: Union[str, None] = "a7c3e9d1f5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

HOLD = {"ads_operations": "ads_operations_rollback_hold", "ads_spending_policies": "ads_spending_policies_rollback_hold"}
OPEN_STATES = "('pending', 'in_progress', 'unknown', 'reconciliation_required')"


# Foreign keys of the two tables: dropped while the tables are held (so an older migration can still drop the tables
# they point to), recreated on restore under the same names and with the same ON DELETE behaviour.
FKS = {
    "ads_operations": [
        ("fk_ads_operations_draft_id_ads_studio_drafts", ["draft_id"], "ads_studio_drafts", "SET NULL"),
        ("fk_ads_operations_initiated_by_member_id_team_members", ["initiated_by_member_id"], "team_members", "SET NULL"),
        ("fk_ads_operations_resolved_by_member_id_team_members", ["resolved_by_member_id"], "team_members", "SET NULL"),
        ("fk_ads_operations_workspace_id_workspaces", ["workspace_id"], "workspaces", "CASCADE"),
    ],
    "ads_spending_policies": [
        ("fk_ads_spending_policies_updated_by_member_id_team_members", ["updated_by_member_id"], "team_members", "SET NULL"),
        ("fk_ads_spending_policies_workspace_id_workspaces", ["workspace_id"], "workspaces", "CASCADE"),
    ],
}


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _restore(table: str) -> None:
    """Back from the holding table: apply what the foreign keys would have done meanwhile (rows of a deleted workspace
    are discarded, references to deleted drafts / members become NULL), then recreate the keys."""
    op.rename_table(HOLD[table], table)
    bind = op.get_bind()
    for name, cols, target, ondelete in FKS[table]:
        col = cols[0]
        existing = {fk["name"] for fk in sa.inspect(bind).get_foreign_keys(table)}
        if name in existing:
            continue  # held by a release that still had the keys
        orphan = f"{col} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {target} t WHERE t.id = {table}.{col})"
        if ondelete == "CASCADE":
            bind.execute(sa.text(f"DELETE FROM {table} WHERE {orphan}"))
        else:
            bind.execute(sa.text(f"UPDATE {table} SET {col} = NULL WHERE {orphan}"))
        op.create_foreign_key(name, table, target, cols, ["id"], ondelete=ondelete)


def upgrade() -> None:
    if _has_table(HOLD["ads_spending_policies"]):
        _restore("ads_spending_policies")
    else:
        op.create_table(
            "ads_spending_policies",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("max_daily_budget", sa.Numeric(precision=14, scale=2), nullable=True),
            sa.Column("currency", sa.String(length=3), server_default="INR", nullable=False),
            sa.Column("note", sa.String(length=300), nullable=True),
            sa.Column("updated_by_member_id", sa.String(length=80), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("workspace_id", sa.String(length=64), nullable=False),
            sa.CheckConstraint("max_daily_budget IS NULL OR max_daily_budget > 0", name=op.f("ck_ads_spending_policies_max_daily_budget_positive")),
            sa.ForeignKeyConstraint(["updated_by_member_id"], ["team_members.id"],
                                    name=op.f("fk_ads_spending_policies_updated_by_member_id_team_members"), ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_ads_spending_policies_workspace_id_workspaces"),
                                    ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_ads_spending_policies")),
            sa.UniqueConstraint("workspace_id", name="uq_ads_spending_policies_workspace"),
        )
        op.create_index(op.f("ix_ads_spending_policies_workspace_id"), "ads_spending_policies", ["workspace_id"], unique=False)

    if _has_table(HOLD["ads_operations"]):
        _restore("ads_operations")
    else:
        op.create_table(
            "ads_operations",
            sa.Column("id", sa.String(length=40), nullable=False),
            sa.Column("draft_id", sa.String(length=64), nullable=True),
            sa.Column("target_key", sa.String(length=120), nullable=False),
            sa.Column("operation", sa.String(length=16), nullable=False),
            sa.Column("state", sa.String(length=32), server_default="pending", nullable=False),
            sa.Column("initiated_by", sa.String(length=64), server_default="member", nullable=False),
            sa.Column("initiated_by_member_id", sa.String(length=80), nullable=True),
            sa.Column("agent_action_id", sa.String(length=64), nullable=True),
            sa.Column("credential_kind", sa.String(length=32), nullable=True),
            sa.Column("credential_generation", sa.Integer(), nullable=True),
            sa.Column("ad_account_id", sa.String(length=64), nullable=True),
            sa.Column("idempotency_key", sa.String(length=128), nullable=False),
            sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("request", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
            sa.Column("provider_ref", sa.String(length=32), nullable=True),
            sa.Column("provider_ids", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
            sa.Column("provider_state", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
            sa.Column("attempt_started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("attempt_finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("error_class", sa.String(length=40), nullable=True),
            sa.Column("error_message", sa.String(length=400), nullable=True),
            sa.Column("reconciliation", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
            sa.Column("reconcile_attempts", sa.Integer(), server_default="0", nullable=False),
            sa.Column("last_reconciled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("next_reconcile_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("resolution", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("resolved_by_member_id", sa.String(length=80), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("audit_request_id", sa.String(length=64), nullable=True),
            sa.Column("workspace_id", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.CheckConstraint("operation IN ('publish', 'activate', 'pause', 'resume', 'budget', 'rename')",
                               name=op.f("ck_ads_operations_operation_values")),
            sa.CheckConstraint("state IN ('pending', 'in_progress', 'confirmed', 'rejected', 'unknown', 'reconciliation_required', "
                               "'manually_resolved')", name=op.f("ck_ads_operations_state_values")),
            sa.ForeignKeyConstraint(["draft_id"], ["ads_studio_drafts.id"], name=op.f("fk_ads_operations_draft_id_ads_studio_drafts"),
                                    ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["initiated_by_member_id"], ["team_members.id"],
                                    name=op.f("fk_ads_operations_initiated_by_member_id_team_members"), ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["resolved_by_member_id"], ["team_members.id"],
                                    name=op.f("fk_ads_operations_resolved_by_member_id_team_members"), ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_ads_operations_workspace_id_workspaces"), ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_ads_operations")),
            sa.UniqueConstraint("workspace_id", "idempotency_key", name="uq_ads_operations_idempotency_key"),
        )
        op.create_index(op.f("ix_ads_operations_draft_id"), "ads_operations", ["draft_id"], unique=False)
        op.create_index("ix_ads_operations_due", "ads_operations", ["state", "next_reconcile_at"], unique=False)
        op.create_index(op.f("ix_ads_operations_workspace_id"), "ads_operations", ["workspace_id"], unique=False)
        op.create_index("ix_ads_operations_workspace_state", "ads_operations", ["workspace_id", "state"], unique=False)
        op.create_index("uq_ads_operations_one_open_per_target", "ads_operations", ["workspace_id", "target_key"], unique=True,
                        postgresql_where=sa.text(f"state IN {OPEN_STATES}"))
    carry_over_unit4_evidence()


def carry_over_unit4_evidence() -> None:
    """ADS-R: Unit 4 ``unresolved`` drafts → ``reconciliation_required`` operations (evidence copied, draft untouched);
    Unit 4 manual resolutions → ``manually_resolved`` operations. Idempotent (safe after a restore)."""
    bind = op.get_bind()
    operation = ("CASE COALESCE(d.result->'unresolved'->>'operation', 'publish') WHEN 'activate' THEN 'activate' WHEN 'pause' THEN 'pause' "
                 "WHEN 'rename' THEN 'rename' WHEN 'budget' THEN 'budget' ELSE 'publish' END")
    now_text = "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"')"
    evidence = (f"jsonb_build_array(jsonb_build_object('at', {now_text}, 'source', 'unit4_draft_evidence', 'result', 'unresolved', "
                "'detail', COALESCE(d.result->'unresolved', '{}'::jsonb)))")
    bind.execute(sa.text(f"""
        INSERT INTO ads_operations (id, workspace_id, draft_id, target_key, operation, state, initiated_by, idempotency_key,
                                    request_fingerprint, request, provider_ids, error_class, error_message, reconciliation)
        SELECT 'aop_u4' || substr(md5(d.id), 1, 18), d.workspace_id, d.id, 'draft:' || d.id, {operation}, 'reconciliation_required',
               'system', 'unit4-unresolved:' || d.id, md5('unit4-unresolved:' || d.id),
               jsonb_build_object('source', 'unit4_unresolved_draft'), COALESCE(d.meta_ids, '{{}}'::jsonb), 'unknown_outcome',
               'Recorded by Unit 4 as unresolved: Meta did not confirm this change. Carried into the operation journal.', {evidence}
          FROM ads_studio_drafts d
         WHERE d.status = 'unresolved'
           AND NOT EXISTS (SELECT 1 FROM ads_operations o WHERE o.workspace_id = d.workspace_id AND o.target_key = 'draft:' || d.id
                            AND o.state IN {OPEN_STATES})
           AND NOT EXISTS (SELECT 1 FROM ads_operations o WHERE o.workspace_id = d.workspace_id
                            AND o.idempotency_key = 'unit4-unresolved:' || d.id)
    """))
    bind.execute(sa.text(f"""
        INSERT INTO ads_operations (id, workspace_id, draft_id, target_key, operation, state, initiated_by, idempotency_key,
                                    request_fingerprint, request, provider_ids, error_class, reconciliation, resolution, resolved_at)
        SELECT 'aop_m4' || substr(md5(d.id), 1, 18), d.workspace_id, d.id, 'draft:' || d.id, {operation}, 'manually_resolved', 'system',
               'unit4-manual:' || d.id, md5('unit4-manual:' || d.id), jsonb_build_object('source', 'unit4_manual_resolution'),
               COALESCE(d.meta_ids, '{{}}'::jsonb), 'unknown_outcome', {evidence},
               jsonb_build_object('kind', 'human', 'source', 'unit4_documented_procedure', 'record', d.result->'manual_resolution',
                                  'draft_status', d.status),
               now()
          FROM ads_studio_drafts d
         WHERE d.status <> 'unresolved' AND d.result ? 'manual_resolution'
           AND NOT EXISTS (SELECT 1 FROM ads_operations o WHERE o.workspace_id = d.workspace_id
                            AND o.idempotency_key = 'unit4-manual:' || d.id)
    """))


class OpenAdOperations(RuntimeError):
    """Raised by the downgrade while advertising operations are open (see the module docstring)."""


def refuse_while_open() -> None:
    rows = op.get_bind().execute(sa.text(
        f"SELECT id, workspace_id, operation, state FROM ads_operations WHERE state IN {OPEN_STATES} ORDER BY workspace_id, id LIMIT 50")).all()
    if rows:
        listed = ", ".join(f"{r.id} ({r.operation}, {r.state}, workspace {r.workspace_id})" for r in rows)
        raise OpenAdOperations(
            f"Refusing to downgrade below b5d2f8a4c6e1: {len(rows)}{'+' if len(rows) == 50 else ''} advertising operation(s) are still "
            f"open: {listed}. The older release cannot represent an operation whose Meta outcome is unknown and could present it as "
            "retryable or activatable. Nothing was changed. Resolve each one in NADIA ('Check with Meta', or an Owner/Admin records "
            "the outcome verified in Meta Ads Manager), then retry (docs/OPERATIONS.md).")


def downgrade() -> None:
    refuse_while_open()  # first, before any change
    bind = op.get_bind()
    for table in ("ads_operations", "ads_spending_policies"):
        if not bind.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")).scalar():
            op.drop_table(table)  # nothing to keep (as with the notification holding tables, held only when non-empty)
            continue
        op.rename_table(table, HOLD[table])
        for name, _cols, _target, _ondelete in FKS[table]:
            op.drop_constraint(name, HOLD[table], type_="foreignkey")  # rows kept; older migrations stay droppable
