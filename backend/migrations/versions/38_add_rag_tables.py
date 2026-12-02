"""add rag tables

Revision ID: 38_rag_tables
Revises: b7c8d9e0f1a2
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa

revision = "38_rag_tables"
down_revision = "b7c8d9e0f1a2"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table(
        "rag_queries",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("answer", sa.Text, nullable=False),
        sa.Column("sources", sa.JSON, nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_rag_queries_user_company_created", "rag_queries", ["user_id","company_id","created_at"])
    op.create_table(
        "document_chunks",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("chunk_index", sa.Integer, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("source_page", sa.Integer, nullable=True),
        sa.Column("indexed_at", sa.DateTime, nullable=False),
    )
    op.create_unique_constraint("uq_document_chunk_doc_idx", "document_chunks", ["document_id","chunk_index"])
    op.create_index("ix_document_chunks_company_doc", "document_chunks", ["company_id","document_id"])

def downgrade():
    op.drop_table("document_chunks")
    op.drop_table("rag_queries")
