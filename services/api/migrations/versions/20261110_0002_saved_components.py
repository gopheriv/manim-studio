"""Add saved validated graph components.

Revision ID: 20261110_0002
Revises: 20261109_0001
Create Date: 2026-11-10
"""
from alembic import op
import sqlalchemy as sa


revision = "20261110_0002"
down_revision = "20261109_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "saved_components",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("document", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_saved_components_name", "saved_components", ["name"], unique=False)
    op.create_index("ix_saved_components_created_at", "saved_components", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_saved_components_created_at", table_name="saved_components")
    op.drop_index("ix_saved_components_name", table_name="saved_components")
    op.drop_table("saved_components")
