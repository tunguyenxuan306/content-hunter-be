"""Initial database schema

Revision ID: 20251206_initial
Revises:
Create Date: 2026-12-06
"""

from alembic import op
import app.models  # noqa: F401
from app.db import Base

revision = "20251206_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    initial_tables = [
        "users",
        "connected_accounts",
        "pages",
        "sources",
        "posts",
        "media_assets",
        "approvals",
        "scheduled_posts",
        "publish_logs",
    ]
    Base.metadata.create_all(
        bind=op.get_bind(),
        tables=[Base.metadata.tables[name] for name in initial_tables],
    )


def downgrade() -> None:
    initial_tables = [
        "users",
        "connected_accounts",
        "pages",
        "sources",
        "posts",
        "media_assets",
        "approvals",
        "scheduled_posts",
        "publish_logs",
    ]
    Base.metadata.drop_all(
        bind=op.get_bind(),
        tables=[Base.metadata.tables[name] for name in initial_tables],
    )
