"""ads_edit_copy_operations (P1-13)

Two new journalled advertising operations (P0-2):

* ``edit``: one change to a published ad set (targeting age/gender, bid amount, end time) or ad (name), sent to Meta and
  recorded like every other mutation (pending → confirmed / rejected / unknown, never resent when unknown).
* ``copy``: Meta's ``/{campaign}/copies`` deep copy, always ``status_option=PAUSED``, tracked as a new Ad Studio draft
  linked to the copied Meta ids.

Only the CHECK constraint on ``ads_operations.operation`` changes. Downgrade refuses while any ``edit`` or ``copy``
operation exists (the old constraint could not hold them, and the journal is evidence that must not be dropped).

Revision ID: e7b9d1f3a5c8
Revises: d5f7a9c1e3b6
Create Date: 2026-12-28 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e7b9d1f3a5c8"
down_revision: Union[str, None] = "d5f7a9c1e3b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = "operation IN ('publish', 'activate', 'pause', 'resume', 'budget', 'rename')"
NEW = "operation IN ('publish', 'activate', 'pause', 'resume', 'budget', 'rename', 'edit', 'copy')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_ads_operations_operation_values"), "ads_operations", type_="check")
    op.create_check_constraint(op.f("ck_ads_operations_operation_values"), "ads_operations", NEW)


def downgrade() -> None:
    count = op.get_bind().execute(sa.text("SELECT count(*) FROM ads_operations WHERE operation IN ('edit', 'copy')")).scalar()
    if count:
        raise RuntimeError(f"{count} edit/copy ad operations exist; the journal cannot be dropped. Keep this revision, or "
                           "archive those operations under an approved procedure first.")
    op.drop_constraint(op.f("ck_ads_operations_operation_values"), "ads_operations", type_="check")
    op.create_check_constraint(op.f("ck_ads_operations_operation_values"), "ads_operations", OLD)
