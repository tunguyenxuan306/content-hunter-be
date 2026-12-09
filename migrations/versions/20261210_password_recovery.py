"""Add expiring, single-use password recovery tokens.

Revision ID: 20261210_password_recovery
Revises: 20261210_automation_control
"""

from alembic import op
import sqlalchemy as sa

revision = "20261210_password_recovery"
down_revision = "20261210_automation_control"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "password_reset_tokens" not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            "password_reset_tokens",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("token_digest", sa.String(length=64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("token_digest"),
        )
        op.create_index("ix_password_reset_tokens_user_id", "password_reset_tokens", ["user_id"])
        op.create_index("ix_password_reset_tokens_expires_at", "password_reset_tokens", ["expires_at"])


def downgrade() -> None:
    raise RuntimeError("Password recovery tokens must be retired through a forward migration, not a downgrade.")
