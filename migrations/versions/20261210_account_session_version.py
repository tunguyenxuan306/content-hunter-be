"""Add per-user session version for access-token revocation.

Revision ID: 20261210_account_sessions
Revises: 20261210_brand_ownership
"""

from alembic import op
import sqlalchemy as sa

revision = "20261210_account_sessions"
down_revision = "20261210_brand_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("users")}
    if "session_version" not in columns:
        op.add_column(
            "users",
            sa.Column("session_version", sa.Integer(), nullable=False, server_default="0"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("users")}
    if "session_version" in columns:
        op.drop_column("users", "session_version")
