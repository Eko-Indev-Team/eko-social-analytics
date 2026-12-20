"""report_attachments (P2-3c, P2-2)

Lets a scheduled live report e-mail carry its stored run as CSV and/or XLSX, and keeps the figures it sends immutable.

* ``reports.attachment_format`` (NULL | 'csv' | 'xlsx' | 'both'): what a live report's delivery e-mails attach. NULL
  (the default, and the only value a sample report may have) attaches nothing.
* ``report_runs.figures_sha256``: SHA-256 of the stored figures (canonical JSON), set when a run's figures are stored.
  Existing runs with figures are backfilled. A trigger refuses any later change to ``figures`` or the digest, so an
  e-mail, an export and a retry all read the same numbers; the sender also re-checks the digest before attaching.
* ``notification_deliveries.attachments`` (JSONB): the files the SMTP server accepted with the message (name, bytes,
  SHA-256), written only after acceptance. ``attachment_note``: why files were left out (too_large, figures_changed,
  no_figures, unverified), so nothing claims an attachment that was not sent.

Downgrade drops the trigger and the columns (attachment choices, digests and attachment records are lost; figures and
deliveries stay).

Revision ID: d5f7a9c1e3b6
Revises: c4e6a8b0d2f5
Create Date: 2026-12-26 12:00:00.000000

"""
import hashlib
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'd5f7a9c1e3b6'
down_revision: Union[str, None] = 'c4e6a8b0d2f5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _digest(figures) -> str:  # same canonical form as app.services.saved_live_reports.figures_digest
    return hashlib.sha256(json.dumps(figures, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def upgrade() -> None:
    op.add_column('reports', sa.Column('attachment_format', sa.String(length=8), nullable=True))
    op.create_check_constraint('attachment_format', 'reports',
                               "attachment_format IS NULL OR (source = 'live' AND attachment_format IN ('csv', 'xlsx', 'both'))")
    op.add_column('report_runs', sa.Column('figures_sha256', sa.String(length=64), nullable=True))
    op.create_check_constraint('figures_digest', 'report_runs', "figures_sha256 IS NULL OR figures IS NOT NULL")
    bind = op.get_bind()
    for run_id, figures in bind.execute(sa.text("SELECT id, figures FROM report_runs WHERE figures IS NOT NULL")).all():
        bind.execute(sa.text("UPDATE report_runs SET figures_sha256 = :d WHERE id = :i"), {"d": _digest(figures), "i": run_id})
    op.execute("""
        CREATE FUNCTION report_runs_figures_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.figures_sha256 IS NOT NULL AND (NEW.figures IS DISTINCT FROM OLD.figures
                                                   OR NEW.figures_sha256 IS DISTINCT FROM OLD.figures_sha256) THEN
                RAISE EXCEPTION 'report run figures are immutable once stored (run %)', OLD.id USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
    """)
    op.execute("CREATE TRIGGER trg_report_runs_figures_immutable BEFORE UPDATE ON report_runs "
               "FOR EACH ROW EXECUTE FUNCTION report_runs_figures_immutable()")
    op.add_column('notification_deliveries', sa.Column('attachments', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('notification_deliveries', sa.Column('attachment_note', sa.String(length=40), nullable=True))


def downgrade() -> None:
    op.drop_column('notification_deliveries', 'attachment_note')
    op.drop_column('notification_deliveries', 'attachments')
    op.execute("DROP TRIGGER IF EXISTS trg_report_runs_figures_immutable ON report_runs")
    op.execute("DROP FUNCTION IF EXISTS report_runs_figures_immutable()")
    op.drop_constraint(op.f('ck_report_runs_figures_digest'), 'report_runs', type_='check')
    op.drop_column('report_runs', 'figures_sha256')
    op.drop_constraint(op.f('ck_reports_attachment_format'), 'reports', type_='check')
    op.drop_column('reports', 'attachment_format')
