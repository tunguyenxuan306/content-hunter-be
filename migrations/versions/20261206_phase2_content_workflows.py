"""Add Phase 2 content workflow fields without replacing existing data.

Revision ID: 20261206_phase2
Revises: 20251206_initial
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261206_phase2"
down_revision = "20251206_initial"
branch_labels = None
depends_on = None


ADDITIONS = {
    "sources": [
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.text("CURRENT_TIMESTAMP")),
    ],
    "posts": [
        sa.Column("hashtags", sa.JSON(), nullable=True),
        sa.Column("edit_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ],
    "media_assets": [
        sa.Column("sha256", sa.String(64), nullable=False, server_default=""),
        sa.Column("width", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("height", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("thumbnail_key", sa.String(1024), nullable=False, server_default=""),
        sa.Column("provenance", sa.String(32), nullable=False, server_default="user_upload"),
        sa.Column("usage_permissions", sa.Text(), nullable=False, server_default="User confirms they have rights to use this image."),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
    ],
}


def upgrade() -> None:
    bind = op.get_bind()
    from app.db import Base
    import app.models  # noqa: F401

    Base.metadata.create_all(
        bind=bind,
        tables=[
            Base.metadata.tables["source_permissions"],
            Base.metadata.tables["scan_jobs"],
        ],
    )
    for table_name, columns in ADDITIONS.items():
        existing_columns = {column["name"] for column in inspect(bind).get_columns(table_name)}
        for column in columns:
            if column.name not in existing_columns:
                op.add_column(table_name, column)
    for table_name, index_name, column_name, unique in (
        ("sources", "ix_sources_status", "status", False),
        ("media_assets", "ix_media_assets_sha256", "sha256", False),
        ("media_assets", "ix_media_assets_is_deleted", "is_deleted", False),
        ("media_assets", "uq_media_assets_sha256", "sha256", True),
    ):
        existing_indexes = {index["name"] for index in inspect(bind).get_indexes(table_name)}
        if index_name not in existing_indexes:
            if unique:
                op.create_index(
                    index_name,
                    table_name,
                    [column_name],
                    unique=True,
                    sqlite_where=sa.text("sha256 != ''"),
                    postgresql_where=sa.text("sha256 != ''"),
                )
            else:
                op.create_index(index_name, table_name, [column_name])
    op.execute(
        "UPDATE sources SET status = UPPER(status) "
        "WHERE LOWER(status) IN ('connected', 'pending_authorization', 'unsupported', 'disconnected', 'error')"
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    for table_name, index_name in (
        ("media_assets", "uq_media_assets_sha256"),
        ("media_assets", "ix_media_assets_sha256"),
        ("media_assets", "ix_media_assets_is_deleted"),
        ("sources", "ix_sources_status"),
    ):
        existing_indexes = {index["name"] for index in inspect(bind).get_indexes(table_name)}
        if index_name in existing_indexes:
            op.drop_index(index_name, table_name=table_name)
    for table_name, columns in reversed(list(ADDITIONS.items())):
        existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
        for column in reversed(columns):
            if column.name in existing_columns:
                op.drop_column(table_name, column.name)
    for table_name in ("scan_jobs", "source_permissions"):
        if table_name in inspect(bind).get_table_names():
            op.drop_table(table_name)
