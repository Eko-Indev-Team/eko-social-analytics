"""lead_form_discovery (ADS-OAUTH-3)

Additive only: one column, ``facebook_business_connections.forms_sync`` (JSONB, NOT NULL, default ``{}``). It records the
state of the last lead-form refresh of the selected Page:

- ``attemptedAt``: when NADIA last asked Meta (the rate limit is applied to this);
- ``refreshedAt``: the last successful read;
- ``error``: ``permission_missing``, ``pagination_incomplete``, ``token_expired``, ``page_token_unavailable`` or
  ``meta_error``, else null;
- ``partial``: true when Meta had more pages than NADIA reads;
- ``added``: the number of forms the last read found;
- ``trigger``: ``sync``, ``webhook`` or ``manual``.

Identifiers and timestamps only: no personal data. Existing rows get ``{}``, which means "never refreshed since this
release". The stored form list (``forms``) is not rewritten here. The first refresh adds ``discoveredAt`` / ``source`` to
newly found forms and never removes one.

Downgrade drops the column. Only refresh bookkeeping is lost; the forms themselves stay in ``forms``.

Revision ID: a3c9e5f7b1d4
Revises: e8b4a1c7d2f6
Create Date: 2026-12-17 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a3c9e5f7b1d4'
down_revision: Union[str, None] = 'e8b4a1c7d2f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("facebook_business_connections",
                  sa.Column("forms_sync", postgresql.JSONB(), server_default="{}", nullable=False))


def downgrade() -> None:
    op.drop_column("facebook_business_connections", "forms_sync")
