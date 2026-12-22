"""workspace_pixel (ADS-OAUTH-2)

Additive only, on ``facebook_business_connections``:

- ``pixels`` (JSONB, NOT NULL, default ``[]``): the Meta Pixels / Datasets the selected ad account can use, as last read
  from Meta (``GET act_<id>/adspixels``: ``id``, ``name`` only);
- ``pixel_id`` (nullable): the Pixel an Admin selected for website-conversion ads;
- ``pixel_verified_at`` (nullable): when the selected Pixel was last confirmed in that list.

Identifiers and names only: no personal data. Existing rows get ``[]`` / NULL, which means "no Pixel selected": website
conversion objectives stay unavailable (as with the empty legacy META_ADS_PIXEL_ID) and lead-form ads are unaffected.

Downgrade drops the three columns. Only the Pixel selection is lost; an Admin selects it again after an upgrade.

Revision ID: b4d2e6f8a1c3
Revises: a3c9e5f7b1d4
Create Date: 2026-12-18 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b4d2e6f8a1c3'
down_revision: Union[str, None] = 'a3c9e5f7b1d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("facebook_business_connections",
                  sa.Column("pixels", postgresql.JSONB(), server_default="[]", nullable=False))
    op.add_column("facebook_business_connections", sa.Column("pixel_id", sa.String(length=64), nullable=True))
    op.add_column("facebook_business_connections", sa.Column("pixel_verified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("facebook_business_connections", "pixel_verified_at")
    op.drop_column("facebook_business_connections", "pixel_id")
    op.drop_column("facebook_business_connections", "pixels")
