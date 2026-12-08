"""add share link email fields and log table for Spec 40 Addendum

Revision ID: 41_share_link_email
Revises: 40_share_link_tables
Create Date: 2026-12-06

This migration adds email notification capabilities to share links:
- Adds email fields to share_links table
- Creates share_link_email_log table for delivery tracking
"""
from alembic import op
import sqlalchemy as sa

revision = "41_share_link_email"
down_revision = "40_share_link_tables"
branch_labels = None
depends_on = None


def upgrade():
    # Add columns to share_links table
    op.add_column("share_links", sa.Column("email_sent_at", sa.DateTime, nullable=True))
    op.add_column("share_links", sa.Column("email_sent_by", sa.Integer, nullable=True))
    op.add_column("share_links", sa.Column("email_recipient_count", sa.Integer, nullable=False, server_default="0"))

    # Create index on email_sent_at for queries
    op.create_index("ix_share_links_email_sent_at", "share_links", ["email_sent_at"])

    # Create share_link_email_log table
    op.create_table(
        "share_link_email_log",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("share_link_id", sa.Integer, sa.ForeignKey("share_links.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("sent_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("recipient_email", sa.String(255), nullable=False, index=True),
        sa.Column("sent_at", sa.DateTime, nullable=False, index=True),
        sa.Column("success", sa.Boolean, nullable=False, server_default="true", index=True),
        sa.Column("failure_reason", sa.String(500), nullable=True),
        sa.Column("message_subject", sa.String(255), nullable=False),
        sa.Column("ip_address", sa.String(45), nullable=True),
    )


def downgrade():
    op.drop_table("share_link_email_log")
    op.drop_column("share_links", "email_sent_at")
    op.drop_column("share_links", "email_sent_by")
    op.drop_column("share_links", "email_recipient_count")