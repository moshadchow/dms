"""add share link tables for Spec 40

Revision ID: 40_share_link_tables
Revises: 38_rag_tables
Create Date: 2026-12-03
"""
from alembic import op
import sqlalchemy as sa

revision = "40_share_link_tables"
down_revision = "38_rag_tables"
branch_labels = None
depends_on = None

def upgrade():
    # Create share_links table
    op.create_table(
        "share_links",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("directory_id", sa.Integer, sa.ForeignKey("directories.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("token", sa.String(64), nullable=False, unique=True, index=True),
        sa.Column("password_hash", sa.String(128), nullable=True),
        sa.Column("expires_at", sa.DateTime, nullable=True, index=True),
        sa.Column("max_downloads", sa.Integer, nullable=True),
        sa.Column("download_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default="true", index=True),
        sa.Column("label", sa.String(255), nullable=True),
        sa.Column("allowed_actions", sa.JSON, nullable=False, server_default='["view","download","download-zip"]'),
        sa.Column("created_at", sa.DateTime, nullable=False, index=True),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )

    # Create share_link_access_log table
    op.create_table(
        "share_link_access_log",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("share_link_id", sa.Integer, sa.ForeignKey("share_links.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("accessed_at", sa.DateTime, nullable=False, index=True),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column("user_agent", sa.String(500), nullable=True),
        sa.Column("action", sa.String(32), nullable=False, index=True),
        sa.Column("success", sa.Boolean, nullable=False, server_default="true", index=True),
        sa.Column("failure_reason", sa.String(255), nullable=True),
    )

def downgrade():
    op.drop_table("share_link_access_log")
    op.drop_table("share_links")