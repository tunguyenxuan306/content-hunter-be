"""Persist background process heartbeats and scan leases.

Revision ID: 20261211_background_runtime
Revises: 20261210_password_recovery
"""
from alembic import op
import sqlalchemy as sa

revision = "20261211_background_runtime"
down_revision = "20261210_password_recovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scan_jobs", sa.Column("queued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False))
    op.add_column("scan_jobs", sa.Column("last_enqueued_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("scan_jobs", sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("scan_jobs", sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False))
    op.add_column("scan_jobs", sa.Column("lease_token", sa.String(64), nullable=True))
    op.add_column("scan_jobs", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_scan_jobs_lease_expires_at", "scan_jobs", ["lease_expires_at"])
    op.create_table(
        "background_process_heartbeats",
        sa.Column("role", sa.String(32), primary_key=True),
        sa.Column("instance_id", sa.String(128), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="online"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_background_process_heartbeats_last_seen_at", "background_process_heartbeats", ["last_seen_at"])


def downgrade() -> None:
    # Forward-only: rolling back application code must retain runtime state and
    # the applied Alembic revision. Never downgrade this schema or its data.
    raise RuntimeError("20261211_background_runtime is forward-only; roll back to the compatibility image")
