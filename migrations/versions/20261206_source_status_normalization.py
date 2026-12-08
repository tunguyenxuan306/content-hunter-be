"""Normalize legacy source connection statuses.

Revision ID: 20261206_source_status
Revises: 20261206_phase2
"""

from alembic import op

revision = "20261206_source_status"
down_revision = "20261206_phase2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE sources SET status = UPPER(status) "
        "WHERE LOWER(status) IN ('connected', 'pending_authorization', 'unsupported', 'disconnected', 'error')"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE sources SET status = LOWER(status) "
        "WHERE UPPER(status) IN ('CONNECTED', 'PENDING_AUTHORIZATION', 'UNSUPPORTED', 'DISCONNECTED', 'ERROR')"
    )
