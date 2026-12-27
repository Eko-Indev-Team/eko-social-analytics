"""live_saved_reports (P2-3)

Lets a saved report read a live workspace's synced sources instead of the sample ``instagram_accounts`` table, and
records each generation as a run with its own state and figures.

* ``reports.source`` ('sample' | 'live', default 'sample'): every existing row stays a sample report, unchanged.
* ``reports.account_id`` becomes nullable; a CHECK keeps it required for sample reports and empty for live ones.
* ``reports.period_days`` (7 / 28 / 30 / 90): a live report's on-demand period. Required for live, empty for sample.
* ``reports.status`` also accepts 'queued' and 'no_data' (VARCHAR + CHECK, as before).
* New ``report_runs``: one generation of a live report (manual or scheduled) with its period, state
  (queued / generating / ready / no_data / failed), bounded attempts, the server-computed figures and when its
  recipients were notified. A scheduled period has at most one run (partial unique index), so a period is delivered once.

Downgrade refuses while live saved reports exist (it would have to delete them or break ``account_id NOT NULL``); with
none, it drops ``report_runs`` and the new columns and restores the original constraints. Sample reports are untouched
both ways.

Revision ID: c4e6a8b0d2f5
Revises: b7e2d4f6a8c1
Create Date: 2026-12-24 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'c4e6a8b0d2f5'
down_revision: Union[str, None] = 'b7e2d4f6a8c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_STATUSES = ("ready", "ready_demo", "generating", "scheduled", "failed", "archived")
NEW_STATUSES = OLD_STATUSES + ("queued", "no_data")
RUN_STATUSES = ("queued", "generating", "ready", "no_data", "failed")


def _in(values) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.add_column("reports", sa.Column("source", sa.String(length=14), server_default="sample", nullable=False))
    op.create_check_constraint("report_source", "reports", f"source IN ({_in(('sample', 'live'))})")
    op.add_column("reports", sa.Column("period_days", sa.Integer(), nullable=True))
    op.alter_column("reports", "account_id", existing_type=sa.String(length=40), nullable=True)
    op.create_check_constraint(
        "source_fields", "reports",
        "(source = 'sample' AND account_id IS NOT NULL AND period_days IS NULL) OR "
        "(source = 'live' AND account_id IS NULL AND period_days IS NOT NULL AND period_days IN (7, 28, 30, 90))",
    )
    op.drop_constraint(op.f("ck_reports_report_status"), "reports", type_="check")
    op.create_check_constraint("report_status", "reports", f"status IN ({_in(NEW_STATUSES)})")

    op.create_table(
        "report_runs",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("report_id", sa.String(length=40), nullable=False),
        sa.Column("trigger", sa.Enum("manual", "schedule", name="report_run_trigger", native_enum=False, create_constraint=True,
                                     length=16), nullable=False),
        sa.Column("period_key", sa.String(length=16), nullable=True),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("status", sa.Enum(*RUN_STATUSES, name="report_run_status", native_enum=False, create_constraint=True, length=18),
                  nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("figures", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("requested_by", sa.String(length=160), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("workspace_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("period_to >= period_from", name=op.f("ck_report_runs_period_order")),
        sa.CheckConstraint("(trigger = 'schedule') = (period_key IS NOT NULL)", name=op.f("ck_report_runs_schedule_key")),
        sa.ForeignKeyConstraint(["report_id"], ["reports.id"], name=op.f("fk_report_runs_report_id_reports"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=op.f("fk_report_runs_workspace_id_workspaces"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_runs")),
    )
    op.create_index(op.f("ix_report_runs_report_id"), "report_runs", ["report_id"], unique=False)
    op.create_index(op.f("ix_report_runs_workspace_id"), "report_runs", ["workspace_id"], unique=False)
    op.create_index("ix_report_runs_status_created", "report_runs", ["status", "created_at"], unique=False)
    op.create_index("uq_report_runs_scheduled_period", "report_runs", ["report_id", "period_key"], unique=True,
                    postgresql_where=sa.text("trigger = 'schedule'"))


def downgrade() -> None:
    live = op.get_bind().execute(sa.text("SELECT count(*) FROM reports WHERE source = 'live'")).scalar()
    if live:
        raise RuntimeError(
            f"{live} live saved report(s) exist. Downgrading would have to delete them (account_id becomes NOT NULL again). "
            "Export what you need, delete the live reports, then downgrade."
        )
    op.drop_index("uq_report_runs_scheduled_period", table_name="report_runs", postgresql_where=sa.text("trigger = 'schedule'"))
    op.drop_index("ix_report_runs_status_created", table_name="report_runs")
    op.drop_index(op.f("ix_report_runs_workspace_id"), table_name="report_runs")
    op.drop_index(op.f("ix_report_runs_report_id"), table_name="report_runs")
    op.drop_table("report_runs")
    op.drop_constraint(op.f("ck_reports_report_status"), "reports", type_="check")
    op.create_check_constraint("report_status", "reports", f"status IN ({_in(OLD_STATUSES)})")
    op.drop_constraint(op.f("ck_reports_source_fields"), "reports", type_="check")
    op.alter_column("reports", "account_id", existing_type=sa.String(length=40), nullable=False)
    op.drop_column("reports", "period_days")
    op.drop_constraint(op.f("ck_reports_report_source"), "reports", type_="check")
    op.drop_column("reports", "source")
