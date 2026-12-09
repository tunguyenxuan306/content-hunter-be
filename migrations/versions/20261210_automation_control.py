"""Add fail-closed global publishing stop and request admission timestamp.

Revision ID: 20261210_automation_control
Revises: 20261210_account_sessions
"""

from alembic import op
import sqlalchemy as sa

revision = "20261210_automation_control"
down_revision = "20261210_account_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "automation_control" not in tables:
        op.create_table(
            "automation_control",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("emergency_stop", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("updated_by_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    columns = {column["name"] for column in sa.inspect(bind).get_columns("publish_logs")}
    if "request_started_at" not in columns:
        op.add_column("publish_logs", sa.Column("request_started_at", sa.DateTime(timezone=True), nullable=True))

    control = sa.table("automation_control", sa.column("id", sa.Integer()))
    if bind.execute(sa.select(control.c.id).where(control.c.id == 1)).first() is None:
        bind.execute(control.insert().values(id=1))


def downgrade() -> None:
    raise RuntimeError("Do not downgrade the global publishing stop; use a forward migration to change it.")
