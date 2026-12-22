"""Add pgvector support and retained document content.

Revision ID: b4f8a1c2d9e3
Revises: a7e2c9d4f8b1
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "b4f8a1c2d9e3"
down_revision = "a7e2c9d4f8b1"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("apidocument", sa.Column("content", sa.Text(), nullable=False, server_default=""))
    op.add_column(
        "apidocumentchunk",
        sa.Column("embedding_vector", Vector(dim=128), nullable=True),
    )
    op.create_index(
        "ix_apidocumentchunk_user_document",
        "apidocumentchunk",
        ["user_id", "document_id"],
    )
    op.create_index(
        "ix_apidocumentchunk_embedding_vector",
        "apidocumentchunk",
        ["embedding_vector"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding_vector": "vector_cosine_ops"},
    )


def downgrade():
    op.drop_index(
        "ix_apidocumentchunk_embedding_vector",
        table_name="apidocumentchunk",
    )
    op.drop_index(
        "ix_apidocumentchunk_user_document",
        table_name="apidocumentchunk",
    )
    op.drop_column("apidocumentchunk", "embedding_vector")
    op.drop_column("apidocument", "content")
