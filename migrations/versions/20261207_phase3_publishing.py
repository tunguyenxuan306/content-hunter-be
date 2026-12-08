"""Add secure Page authorization and publishing workflow tables.

Revision ID: 20261207_phase3_pub
Revises: 20261206_source_status
"""

import uuid
from alembic import op
import sqlalchemy as sa
from sqlalchemy import func, inspect, select, update

revision = "20261207_phase3_pub"
down_revision = "20261206_source_status"
branch_labels = None
depends_on = None

ADDITIONS = {
    "pages": [
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("picture_url", sa.String(2048), nullable=True),
        sa.Column("connection_status", sa.String(32), nullable=False, server_default="DISCONNECTED"),
        sa.Column("token_reference", sa.Uuid(), nullable=True),
        sa.Column("is_selected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("tasks", sa.JSON(), nullable=True, server_default=sa.text("'[]'")),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
    ],
    "connected_accounts": [
        sa.Column("meta_user_id", sa.String(255), nullable=True),
        sa.Column("granted_permissions", sa.JSON(), nullable=True, server_default=sa.text("'[]'")),
    ],
    "scheduled_posts": [
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("content_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content_snapshot", sa.Text(), nullable=True),
        sa.Column("media_snapshot", sa.JSON(), nullable=True, server_default=sa.text("'[]'")),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("claim_token", sa.String(64), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("upcoming_notification_sent_at", sa.DateTime(timezone=True), nullable=True),
    ],
    "publish_logs": [
        sa.Column("scheduled_post_id", sa.Uuid(), nullable=True),
        sa.Column("attempt_id", sa.Uuid(), nullable=True),
        sa.Column("idempotency_key", sa.String(255), nullable=True),
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
    ],
}

FOREIGN_KEYS = {
    "pages": (
        ("fk_pages_owner_user_id_users", ["owner_user_id"], "users", ["id"]),
        ("fk_pages_token_reference_connected_accounts", ["token_reference"], "connected_accounts", ["id"]),
    ),
    "scheduled_posts": (
        ("fk_scheduled_posts_owner_user_id_users", ["owner_user_id"], "users", ["id"]),
    ),
    "publish_logs": (
        ("fk_publish_logs_scheduled_post_id_scheduled_posts", ["scheduled_post_id"], "scheduled_posts", ["id"]),
    ),
}


def _create_index(table_name, index_name, columns, *, unique=False, where=None):
    existing = {item["name"] for item in inspect(op.get_bind()).get_indexes(table_name)}
    if index_name not in existing:
        kwargs = {"unique": unique}
        if where is not None:
            kwargs["sqlite_where"] = sa.text(where)
            kwargs["postgresql_where"] = sa.text(where.replace("= 1", "= true"))
        op.create_index(index_name, table_name, columns, **kwargs)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    for table_name, columns in ADDITIONS.items():
        existing = {column["name"] for column in inspector.get_columns(table_name)}
        missing = [column for column in columns if column.name not in existing]
        existing_fks = inspector.get_foreign_keys(table_name)
        missing_fks = [
            fk for fk in FOREIGN_KEYS.get(table_name, ())
            if not any(
                existing["constrained_columns"] == fk[1]
                and existing["referred_table"] == fk[2]
                and existing["referred_columns"] == fk[3]
                for existing in existing_fks
            )
        ]
        if not missing and not missing_fks:
            continue
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table(table_name, recreate="always") as batch:
                for column in missing:
                    batch.add_column(column)
                for name, local_columns, referred_table, referred_columns in missing_fks:
                    batch.create_foreign_key(name, referred_table, local_columns, referred_columns)
        else:
            for column in missing:
                op.add_column(table_name, column)
            for name, local_columns, referred_table, referred_columns in missing_fks:
                op.create_foreign_key(name, table_name, referred_table, local_columns, referred_columns)

    from app.db import Base
    import app.models  # noqa: F401

    Base.metadata.create_all(
        bind=bind,
        tables=[
            Base.metadata.tables["facebook_oauth_states"],
            Base.metadata.tables["scheduling_settings"],
            Base.metadata.tables["notifications"],
            Base.metadata.tables["audit_logs"],
        ],
    )

    rows = bind.execute(select(
        Base.metadata.tables["publish_logs"].c.id,
        Base.metadata.tables["publish_logs"].c.attempt_id,
    )).all()
    for row in rows:
        if row.attempt_id is None:
            bind.execute(
                update(Base.metadata.tables["publish_logs"])
                .where(Base.metadata.tables["publish_logs"].c.id == row.id)
                .values(attempt_id=uuid.uuid4())
            )
    nullable = next(
        column["nullable"]
        for column in inspect(bind).get_columns("publish_logs")
        if column["name"] == "attempt_id"
    )
    if nullable:
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table("publish_logs") as batch:
                batch.alter_column("attempt_id", existing_type=sa.Uuid(), nullable=False)
        else:
            op.alter_column("publish_logs", "attempt_id", existing_type=sa.Uuid(), nullable=False)
    bind.execute(
        Base.metadata.tables["pages"].update()
        .where(Base.metadata.tables["pages"].c.is_connected.is_(True))
        .values(connection_status="DISCONNECTED", is_selected=False)
    )

    schedules = Base.metadata.tables["scheduled_posts"]
    duplicate_slots = bind.execute(
        select(schedules.c.page_id, schedules.c.scheduled_at)
        .where(schedules.c.status.in_(("QUEUED", "PUBLISHING", "PUBLISHED")))
        .group_by(schedules.c.page_id, schedules.c.scheduled_at)
        .having(func.count() > 1)
    ).all()
    for page_id, scheduled_at in duplicate_slots:
        duplicate_ids = bind.execute(
            select(schedules.c.id, schedules.c.post_id)
            .where(
                schedules.c.page_id == page_id,
                schedules.c.scheduled_at == scheduled_at,
                schedules.c.status.in_(("QUEUED", "PUBLISHING", "PUBLISHED")),
            )
            .order_by(schedules.c.id.asc())
        ).all()
        for schedule_id, post_id in duplicate_ids[1:]:
            bind.execute(
                update(schedules)
                .where(schedules.c.id == schedule_id)
                .values(status="NEEDS_RECONCILIATION", claim_token=None, claimed_at=None)
            )
            bind.execute(
                update(Base.metadata.tables["posts"])
                .where(Base.metadata.tables["posts"].c.id == post_id)
                .values(status="NEEDS_RECONCILIATION")
            )
            bind.execute(
                Base.metadata.tables["audit_logs"].insert().values(
                    user_id=None,
                    action="legacy_duplicate_schedule_slot",
                    entity_type="scheduled_post",
                    entity_id=schedule_id,
                    details={"page_id": str(page_id), "reason": "Phase 3 migration found an occupied duplicate slot."},
                    created_at=sa.func.current_timestamp(),
                )
            )

    for table_name, index_name, columns, unique, where in (
        ("pages", "ix_pages_owner_user_id", ["owner_user_id"], False, None),
        ("pages", "ix_pages_connection_status", ["connection_status"], False, None),
        ("pages", "ix_pages_is_selected", ["is_selected"], False, None),
        ("pages", "uq_pages_single_selected", ["is_selected"], True, "is_selected = 1"),
        ("scheduled_posts", "ix_scheduled_posts_owner_user_id", ["owner_user_id"], False, None),
        ("scheduled_posts", "uq_scheduled_active_slot", ["page_id", "scheduled_at"], True, "status IN ('QUEUED', 'PUBLISHING', 'PUBLISHED')"),
        ("publish_logs", "ix_publish_logs_scheduled_post_id", ["scheduled_post_id"], False, None),
        ("publish_logs", "uq_publish_logs_attempt_id", ["attempt_id"], True, None),
        ("publish_logs", "uq_publish_logs_idempotency_key", ["idempotency_key"], True, None),
    ):
        _create_index(table_name, index_name, columns, unique=unique, where=where)


def downgrade() -> None:
    bind = op.get_bind()
    index_names = {
        "pages": ("ix_pages_owner_user_id", "ix_pages_connection_status", "ix_pages_is_selected", "uq_pages_single_selected"),
        "scheduled_posts": ("ix_scheduled_posts_owner_user_id", "uq_scheduled_active_slot"),
        "publish_logs": ("ix_publish_logs_scheduled_post_id", "uq_publish_logs_attempt_id", "uq_publish_logs_idempotency_key"),
    }
    for table_name, names in index_names.items():
        existing = {item["name"] for item in inspect(bind).get_indexes(table_name)}
        for name in names:
            if name in existing:
                op.drop_index(name, table_name=table_name)
    for table_name, columns in reversed(list(ADDITIONS.items())):
        existing = {column["name"] for column in inspect(bind).get_columns(table_name)}
        for column in reversed(columns):
            if column.name in existing:
                op.drop_column(table_name, column.name)
    for table_name in ("audit_logs", "notifications", "scheduling_settings", "facebook_oauth_states"):
        if table_name in inspect(bind).get_table_names():
            op.drop_table(table_name)
