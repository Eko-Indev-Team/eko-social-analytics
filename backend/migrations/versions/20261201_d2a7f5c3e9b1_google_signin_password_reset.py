"""google sign-in and password reset: users.google_sub, nullable password_hash, password_reset_tokens

Revision ID: d2a7f5c3e9b1
Revises: c8e4a2f6d1b9
Create Date: 2026-12-01 12:00:00

* ``users.google_sub`` (unique): the Google account linked on first Google sign-in.
* ``users.password_hash`` becomes nullable: accounts created with Google have no password until they set one.
  The Argon2 CHECK constraint still applies to every non-NULL value.
* ``password_reset_tokens``: single-use reset links, stored only as SHA-256 hashes.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d2a7f5c3e9b1"
down_revision: Union[str, None] = "c8e4a2f6d1b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("google_sub", sa.String(length=255), nullable=True))
    op.create_unique_constraint(op.f("uq_users_google_sub"), "users", ["google_sub"])
    op.alter_column("users", "password_hash", existing_type=sa.Text(), nullable=True)

    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_ip", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_password_reset_tokens_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_password_reset_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_password_reset_tokens_token_hash")),
    )
    op.create_index(op.f("ix_password_reset_tokens_user_id"), "password_reset_tokens", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_password_reset_tokens_user_id"), table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
    # Google-only accounts have no password and cannot satisfy the old NOT NULL rule. Refuse rather than delete them.
    without_password = op.get_bind().execute(sa.text("SELECT count(*) FROM users WHERE password_hash IS NULL")).scalar()
    if without_password:
        raise RuntimeError(f"{without_password} account(s) have no password (Google sign-in only); "
                           "set a password for them or remove them before downgrading.")
    op.alter_column("users", "password_hash", existing_type=sa.Text(), nullable=False)
    op.drop_constraint(op.f("uq_users_google_sub"), "users", type_="unique")
    op.drop_column("users", "google_sub")
