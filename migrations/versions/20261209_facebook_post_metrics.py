"""Store engagement counts returned by Meta Graph API.

Revision ID: 20261209_facebook_post_metrics
Revises: 20261207_phase3_pub
"""

from alembic import op
import sqlalchemy as sa

revision = "20261209_facebook_post_metrics"
down_revision = "20261207_phase3_pub"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source_columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("sources")}
    if "collection_cursor" not in source_columns:
        op.add_column("sources", sa.Column("collection_cursor", sa.String(length=2048), nullable=True))
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("posts")}
    if "facebook_metrics" not in columns:
        op.add_column("posts", sa.Column("facebook_metrics", sa.JSON(), nullable=True))
    if "facebook_post_id" not in columns:
        op.add_column("posts", sa.Column("facebook_post_id", sa.String(length=255), nullable=True))
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("posts")}
    if "uq_posts_facebook_post_id" not in indexes:
        op.create_index(
            "uq_posts_facebook_post_id",
            "posts",
            ["facebook_post_id"],
            unique=True,
            postgresql_where=sa.text("facebook_post_id IS NOT NULL"),
            sqlite_where=sa.text("facebook_post_id IS NOT NULL"),
        )


def downgrade() -> None:
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("posts")}
    if "uq_posts_facebook_post_id" in indexes:
        op.drop_index("uq_posts_facebook_post_id", table_name="posts")
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("posts")}
    if "facebook_post_id" in columns:
        op.drop_column("posts", "facebook_post_id")
    if "facebook_metrics" in columns:
        op.drop_column("posts", "facebook_metrics")
    source_columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("sources")}
    if "collection_cursor" in source_columns:
        op.drop_column("sources", "collection_cursor")
