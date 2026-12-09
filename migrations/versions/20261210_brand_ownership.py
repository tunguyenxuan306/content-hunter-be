"""Add owner scopes and per-user brand profiles without rewriting legacy rows.

Revision ID: 20261210_brand_ownership
Revises: 20261209_facebook_post_metrics
"""

from alembic import op
import sqlalchemy as sa

revision = "20261210_brand_ownership"
down_revision = "20261209_facebook_post_metrics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in ("sources", "posts", "media_assets"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        if "owner_user_id" not in columns:
            op.add_column(table, sa.Column("owner_user_id", sa.Uuid(), nullable=True))
            op.create_foreign_key(
                f"fk_{table}_owner_user_id_users",
                table,
                "users",
                ["owner_user_id"],
                ["id"],
            )
            op.create_index(f"ix_{table}_owner_user_id", table, ["owner_user_id"])

    approval_columns = {column["name"] for column in inspector.get_columns("approvals")}
    if "content_version" not in approval_columns:
        op.add_column("approvals", sa.Column("content_version", sa.Integer(), nullable=True))
    if "media_rights_snapshot" not in approval_columns:
        op.add_column("approvals", sa.Column("media_rights_snapshot", sa.JSON(), nullable=True))

    media_columns = {column["name"] for column in sa.inspect(bind).get_columns("media_assets")}
    rights_columns = (
        ("rights_basis", sa.String(32)),
        ("rights_holder", sa.String(255)),
        ("rights_evidence_url", sa.String(2048)),
        ("rights_confirmed_by_user_id", sa.Uuid()),
        ("rights_confirmed_at", sa.DateTime(timezone=True)),
    )
    for name, type_ in rights_columns:
        if name not in media_columns:
            op.add_column("media_assets", sa.Column(name, type_, nullable=True))
    if "rights_confirmed_by_user_id" not in media_columns:
        op.create_foreign_key(
            "fk_media_assets_rights_confirmed_by_user_id_users",
            "media_assets", "users", ["rights_confirmed_by_user_id"], ["id"],
        )

    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("media_assets")}
    if "uq_media_assets_sha256" in indexes:
        op.drop_index("uq_media_assets_sha256", table_name="media_assets")
    if "uq_media_assets_owner_sha256" not in indexes:
        op.create_index(
            "uq_media_assets_owner_sha256",
            "media_assets",
            ["owner_user_id", "sha256"],
            unique=True,
            postgresql_where=sa.text("sha256 != '' AND owner_user_id IS NOT NULL"),
            sqlite_where=sa.text("sha256 != '' AND owner_user_id IS NOT NULL"),
        )

    tables = set(sa.inspect(bind).get_table_names())
    if "brand_profiles" not in tables:
        op.create_table(
            "brand_profiles",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("brand_name", sa.String(255), nullable=False),
            sa.Column("business_description", sa.Text(), nullable=False, server_default=""),
            sa.Column("industry", sa.String(255), nullable=False, server_default=""),
            sa.Column("products_services", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("target_audience", sa.Text(), nullable=False, server_default=""),
            sa.Column("voice_tone", sa.Text(), nullable=False, server_default=""),
            sa.Column("content_style", sa.Text(), nullable=False, server_default=""),
            sa.Column("preferred_keywords", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("prohibited_keywords", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("key_messages", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("default_cta", sa.Text(), nullable=False, server_default=""),
            sa.Column("contact_info", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("content_rules", sa.Text(), nullable=False, server_default=""),
            sa.Column("verified_facts", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("language", sa.String(8), nullable=False, server_default="vi"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("user_id", name="uq_brand_profiles_user_id"),
        )


def downgrade() -> None:
    # Never remove newly entered brand, ownership, or rights data through an automatic downgrade.
    raise RuntimeError("This data-preserving migration cannot be downgraded automatically.")
